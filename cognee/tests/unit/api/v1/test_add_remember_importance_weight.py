"""POST /api/v1/add and /api/v1/remember take a part's importance as an
``importance_weight`` key in its external_metadata entry.

The routers hand each part to the pipeline as a DataItem carrying the weight,
with the key gone from its metadata; a weight that is not a number from 0 to 1
is refused with 422 before anything runs.
"""

import importlib
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from cognee.api.client import app
from cognee.modules.pipelines.models.PipelineRunInfo import PipelineRunCompleted
from cognee.modules.users.methods import get_authenticated_user

add_pkg = importlib.import_module("cognee.api.v1.add")
remember_pkg = importlib.import_module("cognee.api.v1.remember")

UPLOADS = [
    ("data", ("first.md", b"# First\nlesson", "text/markdown")),
    ("data", ("second.md", b"# Second\nreference", "text/markdown")),
]
METADATA = (
    '[{"effective_date": "2026-11-28", "importance_weight": 0.9}, {"effective_date": "2026-12-01"}]'
)


@pytest.fixture(scope="module")
def test_client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def client(test_client):
    async def override_get_authenticated_user():
        return SimpleNamespace(
            id=str(uuid.uuid4()),
            email="test@example.com",
            is_active=True,
            tenant_id=str(uuid.uuid4()),
        )

    app.dependency_overrides[get_authenticated_user] = override_get_authenticated_user
    yield test_client
    app.dependency_overrides.pop(get_authenticated_user, None)


def _sent_items(mock):
    sent = mock.call_args.args[0]
    return [(item.importance_weight, item.external_metadata) for item in sent]


EXPECTED = [
    (0.9, {"effective_date": "2026-11-28"}),
    (None, {"effective_date": "2026-12-01"}),
]


def test_add_carries_each_parts_weight_out_of_its_metadata(client):
    with patch.object(add_pkg, "add", new_callable=AsyncMock) as mock_add:
        mock_add.return_value = PipelineRunCompleted(
            pipeline_run_id=uuid.uuid4(), dataset_id=uuid.uuid4(), dataset_name="notes"
        )
        response = client.post(
            "/api/v1/add",
            files=UPLOADS,
            data={"datasetName": "notes", "external_metadata": METADATA},
        )

    assert response.status_code == 200, response.text
    assert _sent_items(mock_add) == EXPECTED


def test_remember_carries_each_parts_weight_out_of_its_metadata(client):
    with patch.object(remember_pkg, "remember", new_callable=AsyncMock) as mock_remember:
        mock_remember.return_value = SimpleNamespace(
            status="completed", to_dict=lambda: {"status": "completed"}
        )
        response = client.post(
            "/api/v1/remember",
            files=UPLOADS,
            data={"datasetName": "notes", "external_metadata": METADATA},
        )

    assert response.status_code == 200, response.text
    assert _sent_items(mock_remember) == EXPECTED


@pytest.mark.parametrize("route,target", [("/api/v1/add", "add"), ("/api/v1/remember", "remember")])
def test_a_weight_outside_0_to_1_is_refused_with_422_before_anything_runs(client, route, target):
    package = add_pkg if target == "add" else remember_pkg
    with patch.object(package, target, new_callable=AsyncMock) as mock_call:
        response = client.post(
            route,
            files=UPLOADS,
            data={
                "datasetName": "notes",
                "external_metadata": '[null, {"importance_weight": 1.5}]',
            },
        )

    assert response.status_code == 422, response.text
    body = response.json()
    message = body.get("detail") or body.get("message") or str(body)
    assert "entry 2" in message and "from 0 to 1" in message
    mock_call.assert_not_awaited()
