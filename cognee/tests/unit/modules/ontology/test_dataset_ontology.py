"""A dataset can name an ontology, which extraction on it uses when a call names none.

Uploaded ontologies belong to the account that uploaded them, so a cognify run
used one only when its caller named a key of its own: other accounts' writes,
and the cognify runs improve starts, extracted without it. PUT
/api/v1/datasets/{id}/schema now takes ``ontologyKey`` (an ontology the caller
uploaded), and extraction on the dataset uses it unless the call chose its own.
Real SQLite and real ontology files; no LLM.
"""

import importlib
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import Headers, UploadFile

from cognee.api.v1.ontologies.ontologies import OntologyService
from cognee.modules.data.models import Dataset
from cognee.modules.ontology import dataset_ontology
from cognee.modules.ontology.dataset_ontology import (
    SOURCE_CALL,
    SOURCE_ENVIRONMENT,
    dataset_ontology_resolver,
    ontology_chosen_by_call,
)
from cognee.tests.utils.one_connection_pool import one_connection_relational_engine

egd_module = importlib.import_module("cognee.tasks.graph.extract_graph_from_data")
router_module = importlib.import_module("cognee.api.v1.datasets.routers.get_datasets_router")

ONTOLOGY_TTL = b"""
@prefix ex: <http://example.org/tooling#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:Store a owl:Class ; rdfs:label "store" .
ex:coordinator_dataset a ex:Store ; rdfs:label "coordinator dataset" .
"""


@pytest_asyncio.fixture
async def engine(tmp_path, monkeypatch):
    # Ontology uploads go under the data root, per account.
    monkeypatch.setattr(OntologyService, "base_dir", property(lambda self: tmp_path / "data"))
    dataset_ontology._resolvers.clear()
    async with one_connection_relational_engine(tmp_path, monkeypatch) as engine:
        yield engine
    dataset_ontology._resolvers.clear()


async def _upload(owner, key="coordinator-tooling", content=ONTOLOGY_TTL):
    file = UploadFile(
        file=BytesIO(content),
        filename=f"{key}.ttl",
        headers=Headers({"content-type": "text/turtle"}),
    )
    await OntologyService().upload_ontology(key, file, owner)


async def _dataset(engine, owner):
    dataset = Dataset(id=uuid4(), name="coordinator", owner_id=owner.id)
    async with engine.get_async_session() as session:
        session.add(dataset)
        await session.commit()
    return dataset


def _client(user, dataset):
    """The datasets router as ``user``, who may read and write ``dataset``."""
    from cognee.modules.users.methods import get_authenticated_user

    app = FastAPI()
    app.include_router(router_module.get_datasets_router(), prefix="/api/v1/datasets")
    app.dependency_overrides[get_authenticated_user] = lambda: user
    return TestClient(app)


def _user():
    return SimpleNamespace(id=uuid4(), tenant_id=None, is_superuser=False)


@pytest.fixture
def authorized(monkeypatch):
    holder = {}

    async def get_authorized_existing_datasets(dataset_ids, permission, user):
        return [holder["dataset"]]

    monkeypatch.setattr(
        router_module, "get_authorized_existing_datasets", get_authorized_existing_datasets
    )
    return holder


@pytest.mark.asyncio
async def test_put_names_an_ontology_the_caller_uploaded(engine, authorized):
    owner = _user()
    await _upload(owner)
    authorized["dataset"] = dataset = await _dataset(engine, owner)
    client = _client(owner, dataset)

    put = client.put(
        f"/api/v1/datasets/{dataset.id}/schema", json={"ontologyKey": "coordinator-tooling"}
    )
    body = client.get(f"/api/v1/datasets/{dataset.id}/schema").json()

    assert put.status_code == 200, put.text
    assert body["ontology_key"] == "coordinator-tooling"
    assert body["ontology_owner_id"] == str(owner.id)
    assert body["graph_schema"] is None and body["custom_prompt"] is None


@pytest.mark.asyncio
async def test_put_refuses_a_key_the_caller_did_not_upload(engine, authorized):
    uploader, other = _user(), _user()
    await _upload(uploader)
    authorized["dataset"] = dataset = await _dataset(engine, uploader)
    client = _client(other, dataset)

    put = client.put(
        f"/api/v1/datasets/{dataset.id}/schema", json={"ontologyKey": "coordinator-tooling"}
    )

    assert put.status_code == 409
    assert client.get(f"/api/v1/datasets/{dataset.id}/schema").json()["ontology_key"] is None


@pytest.mark.asyncio
async def test_an_empty_key_clears_it_and_an_omitted_key_keeps_it(engine, authorized):
    owner = _user()
    await _upload(owner)
    authorized["dataset"] = dataset = await _dataset(engine, owner)
    client = _client(owner, dataset)
    url = f"/api/v1/datasets/{dataset.id}/schema"

    client.put(url, json={"ontologyKey": "coordinator-tooling"})
    client.put(url, json={"customPrompt": "Extract tools."})
    kept = client.get(url).json()
    client.put(url, json={"ontologyKey": ""})
    cleared = client.get(url).json()

    assert kept["ontology_key"] == "coordinator-tooling"
    assert kept["custom_prompt"] == "Extract tools."
    assert cleared["ontology_key"] is None and cleared["ontology_owner_id"] is None
    assert cleared["custom_prompt"] == "Extract tools."


@pytest.mark.asyncio
async def test_the_resolver_reads_the_owners_file_whoever_extracts(engine):
    from cognee.api.v1.datasets.routers.get_datasets_router import _store_dataset_schema

    owner = _user()
    await _upload(owner)
    dataset = await _dataset(engine, owner)
    await _store_dataset_schema(dataset.id, None, None, ontology=("coordinator-tooling", owner.id))

    resolver = await dataset_ontology_resolver(dataset.id)
    again = await dataset_ontology_resolver(dataset.id)

    assert resolver is not None
    assert resolver.find_closest_match("coordinator dataset", "individuals") == (
        "coordinator_dataset"
    )
    assert again is resolver  # parsed once while the upload is unchanged


@pytest.mark.asyncio
async def test_no_resolver_when_the_dataset_names_none_or_its_ontology_is_gone(engine):
    from cognee.api.v1.datasets.routers.get_datasets_router import _store_dataset_schema

    owner = _user()
    dataset = await _dataset(engine, owner)
    assert await dataset_ontology_resolver(dataset.id) is None

    await _upload(owner)
    await _store_dataset_schema(dataset.id, None, None, ontology=("coordinator-tooling", owner.id))
    await OntologyService().delete_ontology("coordinator-tooling", owner)

    assert await dataset_ontology_resolver(dataset.id) is None


def test_only_the_environments_choice_gives_way_to_the_dataset():
    from cognee.api.v1.cognify.cognify import resolved_ontology_config

    chosen = {"ontology_config": {"ontology_resolver": object()}}
    turned_off = {"ontology_config": {"ontology_mode": "annotate"}}

    assert ontology_chosen_by_call(None) is False
    assert resolved_ontology_config(None)["ontology_config"]["source"] == SOURCE_ENVIRONMENT
    assert ontology_chosen_by_call(resolved_ontology_config(None)) is False
    assert resolved_ontology_config(chosen)["ontology_config"]["source"] == SOURCE_CALL
    assert ontology_chosen_by_call(resolved_ontology_config(chosen)) is True
    assert ontology_chosen_by_call(resolved_ontology_config(turned_off)) is True
    # A hand-made config naming a resolver, as a direct caller builds it.
    assert ontology_chosen_by_call(chosen) is True


async def _resolver_extraction_uses(config, dataset_resolver):
    """The resolver extract_graph_from_data hands to integration, on a dataset
    whose own ontology resolves to ``dataset_resolver``."""
    from cognee.shared.data_models import KnowledgeGraph

    integrate = AsyncMock(return_value=[])

    async def no_llm(chunks, graph_model, custom_prompt, **kwargs):
        return [KnowledgeGraph(nodes=[], edges=[])]

    chunk = SimpleNamespace(text="text", contains=None, belongs_to_set=[])
    ctx = SimpleNamespace(dataset=SimpleNamespace(id=uuid4()), pipeline_name="cognify")
    with (
        patch.object(egd_module, "integrate_chunk_graphs", integrate),
        patch.object(
            egd_module, "dataset_ontology_resolver", AsyncMock(return_value=dataset_resolver)
        ),
    ):
        await egd_module.extract_graph_from_data(
            [chunk], KnowledgeGraph, config=config, ctx=ctx, calculate_chunk_graphs=no_llm
        )
    return integrate.await_args.args[3]


@pytest.mark.asyncio
async def test_extraction_prefers_the_calls_ontology_then_the_datasets():
    from cognee.api.v1.cognify.cognify import resolved_ontology_config

    datasets, callers = object(), object()

    from_environment = await _resolver_extraction_uses(resolved_ontology_config(None), datasets)
    from_call = await _resolver_extraction_uses(
        resolved_ontology_config({"ontology_config": {"ontology_resolver": callers}}), datasets
    )
    dataset_names_none = await _resolver_extraction_uses(resolved_ontology_config(None), None)

    assert from_environment is datasets
    assert from_call is callers
    assert dataset_names_none is None
