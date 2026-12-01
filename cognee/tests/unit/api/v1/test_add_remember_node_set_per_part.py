"""Each part of one /add or /remember request can carry its own node sets.

A ``node_set`` key in a part's external_metadata entry is that part's own node
sets: the routers hand it on as ``DataItem.node_set``, out of the metadata, and
ingestion stores the request's node_set and the part's together (the request's
first, without repeats). So notes of different kinds can go in one request.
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
    ("data", ("lesson.md", b"# A lesson\ntext", "text/markdown")),
    ("data", ("decision.md", b"# A decision\ntext", "text/markdown")),
    ("data", ("plain.md", b"# Plain\ntext", "text/markdown")),
]
METADATA = (
    '[{"node_set": ["kind:lesson"], "effective_date": "2026-11-28", "importance_weight": 0.8},'
    ' {"node_set": ["kind:decision", "project"]},'
    " null]"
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


EXPECTED = [
    (["kind:lesson"], 0.8, {"effective_date": "2026-11-28"}),
    (["kind:decision", "project"], None, None),
    (None, None, None),
]


def _sent(mock):
    return [
        (item.node_set, item.importance_weight, item.external_metadata)
        for item in mock.call_args.args[0]
    ]


def test_add_hands_each_part_its_own_node_sets_beside_the_requests(client):
    with patch.object(add_pkg, "add", new_callable=AsyncMock) as mock_add:
        mock_add.return_value = PipelineRunCompleted(
            pipeline_run_id=uuid.uuid4(), dataset_id=uuid.uuid4(), dataset_name="notes"
        )
        response = client.post(
            "/api/v1/add",
            files=UPLOADS,
            data={"datasetName": "notes", "node_set": ["project"], "external_metadata": METADATA},
        )

    assert response.status_code == 200, response.text
    assert _sent(mock_add) == EXPECTED
    assert mock_add.call_args.kwargs["node_set"] == ["project"]


def test_remember_hands_each_part_its_own_node_sets(client):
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
    assert _sent(mock_remember) == EXPECTED


@pytest.mark.parametrize(
    "node_set", ['"kind:lesson"', "[1]", '[""]', '{"kind": "lesson"}'], ids=str
)
def test_a_node_set_that_is_not_a_list_of_names_is_refused_naming_the_entry(client, node_set):
    with patch.object(add_pkg, "add", new_callable=AsyncMock) as mock_add:
        response = client.post(
            "/api/v1/add",
            files=UPLOADS[:2],
            data={
                "datasetName": "notes",
                "external_metadata": f'[null, {{"node_set": {node_set}}}]',
            },
        )

    assert response.status_code == 400, response.text
    assert "entry 2" in response.json()["detail"]
    mock_add.assert_not_awaited()
