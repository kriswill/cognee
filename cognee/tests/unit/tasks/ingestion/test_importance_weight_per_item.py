"""A part's importance travels over HTTP as an ``importance_weight`` key in its
external_metadata entry, and its own node sets as a ``node_set`` key.

``parse_external_metadata`` checks the weight is a number from 0 to 1,
``pair_labels_with_data`` lifts it out of the metadata into
``DataItem.importance_weight``, and ``ingest_data`` stores it on a new Data row
in place of the call's weight. From the row on, the path is the Python
``add(importance_weight=...)`` one: documents take the row's weight and chunks
their document's. The node sets are lifted the same way into ``DataItem.node_set``,
which ingestion already stores after the request's.
"""

import importlib
import json
import math
import os
import tempfile
from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from cognee.infrastructure.databases.relational.sqlalchemy.SqlAlchemyAdapter import (
    SQLAlchemyAdapter,
)
from cognee.modules.data.models import Data, Dataset
from cognee.modules.ingestion import StoredFile
from cognee.tasks.documents.classify_documents import classify_documents
from cognee.tasks.ingestion.data_item import (
    DataItem,
    pair_labels_with_data,
    parse_external_metadata,
)
from cognee.tasks.ingestion.exceptions import InvalidImportanceWeightError

ingest_module = importlib.import_module("cognee.tasks.ingestion.ingest_data")

USER = SimpleNamespace(id=uuid4(), tenant_id=None)
DATASET_ID = uuid4()


# --- parsing and lifting ------------------------------------------------------


@pytest.mark.parametrize("weight", [0, 1, 0.25, 0.9])
def test_a_weight_from_0_to_1_parses(weight):
    assert parse_external_metadata(f'[{{"importance_weight": {weight}}}]') == [
        {"importance_weight": weight}
    ]


@pytest.mark.parametrize("weight", ["1.5", "-0.1", '"0.8"', "true", "null", "NaN", "[0.5]"])
def test_a_weight_outside_0_to_1_or_not_a_number_is_refused_naming_the_entry(weight):
    with pytest.raises(InvalidImportanceWeightError) as raised:
        parse_external_metadata(f'[null, {{"source": "a", "importance_weight": {weight}}}]')
    assert raised.value.status_code == 422
    assert "entry 2" in raised.value.message
    assert "from 0 to 1" in raised.value.message


def test_the_weight_is_lifted_out_of_the_metadata_onto_the_item():
    metadata = [{"source": "notes", "importance_weight": 0.9}, {"importance_weight": 0}, None]
    items = pair_labels_with_data(["a", "b", "c"], None, metadata)

    assert [item.importance_weight for item in items] == [0.9, 0.0, None]
    # An entry that carried only the weight leaves no metadata, like a null entry.
    assert [item.external_metadata for item in items] == [{"source": "notes"}, None, None]
    # The caller's dicts are not changed.
    assert metadata[0] == {"source": "notes", "importance_weight": 0.9}


def test_a_weight_on_an_item_paired_without_the_router_is_still_checked():
    with pytest.raises(InvalidImportanceWeightError):
        pair_labels_with_data(["a"], None, [{"importance_weight": math.inf}])


# --- the stored row -----------------------------------------------------------


def _metadata(content_hash):
    return {
        "name": "note.md",
        "file_path": "/tmp/note.md",
        "extension": "md",
        "mime_type": "text/markdown",
        "content_hash": content_hash,
        "file_size": 42,
    }


@asynccontextmanager
async def _fake_open_data_file(_path):
    yield object()


@asynccontextmanager
async def _ingest_harness(content_hash):
    """The real store path against a throwaway SQLite database, as in
    test_ingest_data_node_set_union.py."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        db_path = tmp.name
    engine = SQLAlchemyAdapter(f"sqlite+aiosqlite:///{db_path}")
    await engine.create_database()
    meta = _metadata(content_hash)

    async def _aget_metadata():
        return meta

    async def _aget_identifier():
        return meta["content_hash"]

    classified = SimpleNamespace(
        get_metadata=lambda: meta,
        get_identifier=lambda: meta["content_hash"],
        aget_metadata=_aget_metadata,
        aget_identifier=_aget_identifier,
    )
    dataset = Dataset(id=DATASET_ID, name="ds", owner_id=USER.id)
    try:
        with ExitStack() as stack:
            for name, value in {
                "get_relational_engine": lambda: engine,
                "save_data_item_to_storage_detailed": AsyncMock(
                    return_value=StoredFile(file_path="/tmp/note.md")
                ),
                "get_data_file_path": lambda p: p,
                "open_data_file": _fake_open_data_file,
                "data_item_to_text_file": AsyncMock(
                    return_value=("/tmp/note.md", SimpleNamespace(loader_name="text_loader"))
                ),
                "identify_many": AsyncMock(return_value={}),
                "get_authorized_existing_datasets": AsyncMock(return_value=[]),
                "load_or_create_datasets": AsyncMock(return_value=dataset),
            }.items():
                stack.enter_context(patch.object(ingest_module, name, value))
            stack.enter_context(
                patch.object(ingest_module.ingestion, "classify", lambda _f: classified)
            )
            yield engine
    finally:
        await engine.engine.dispose()
        os.unlink(db_path)


async def _only_row(engine):
    async with engine.get_async_session() as session:
        rows = (await session.execute(Data.__table__.select())).fetchall()
        assert len(rows) == 1
        return await session.get(Data, rows[0].id)


@pytest.mark.asyncio
async def test_the_items_weight_is_stored_on_its_new_row_in_place_of_the_calls():
    async with _ingest_harness("w1") as engine:
        item = DataItem(data="a note", external_metadata={"kind": "lesson"}, importance_weight=0.9)
        await ingest_module.ingest_data(
            data=item, dataset_name="ds", user=USER, importance_weight=0.3
        )
        row = await _only_row(engine)

    assert row.importance_weight == 0.9
    assert row.external_metadata["kind"] == "lesson"
    assert "importance_weight" not in row.external_metadata


@pytest.mark.asyncio
async def test_an_item_without_a_weight_takes_the_calls():
    async with _ingest_harness("w2") as engine:
        await ingest_module.ingest_data(
            data=DataItem(data="a note"), dataset_name="ds", user=USER, importance_weight=0.3
        )
        row = await _only_row(engine)

    assert row.importance_weight == 0.3


@pytest.mark.asyncio
async def test_a_re_add_keeps_the_rows_weight_like_the_python_path():
    """The row's chunks were built with its weight, and a re-add of unchanged
    content builds none, so a new weight on the row would disagree with them."""
    async with _ingest_harness("w3") as engine:
        await ingest_module.ingest_data(
            data=DataItem(data="a note", importance_weight=0.2), dataset_name="ds", user=USER
        )
        first = await _only_row(engine)
        # The same content again: the lookup by content hash finds the first row.
        with patch.object(ingest_module, "identify_many", AsyncMock(return_value={"w3": first.id})):
            await ingest_module.ingest_data(
                data=DataItem(data="a note", importance_weight=0.8), dataset_name="ds", user=USER
            )
        row = await _only_row(engine)

    assert row.importance_weight == 0.2


@pytest.mark.asyncio
async def test_the_document_takes_the_rows_weight_as_on_the_python_path():
    row = Data(
        id=uuid4(),
        name="note",
        extension="md",
        mime_type="text/markdown",
        raw_data_location="/tmp/note.md",
        external_metadata={"kind": "lesson"},
        importance_weight=0.9,
    )
    (document,) = await classify_documents([row])
    assert document.importance_weight == 0.9


# --- a part's own node sets, the same way ------------------------------------


def test_a_parts_node_set_is_lifted_out_of_its_metadata_like_the_weight():
    metadata = [{"node_set": ["kind:lesson"], "source": "notes"}, {"node_set": []}, None]
    items = pair_labels_with_data(["a", "b", "c"], None, metadata)

    assert [item.node_set for item in items] == [["kind:lesson"], [], None]
    assert [item.external_metadata for item in items] == [{"source": "notes"}, None, None]


@pytest.mark.asyncio
async def test_a_parts_node_sets_are_stored_after_the_requests():
    (item,) = pair_labels_with_data(
        ["a note"], None, [{"node_set": ["kind:lesson", "project"], "importance_weight": 0.8}]
    )
    async with _ingest_harness("n1") as engine:
        await ingest_module.ingest_data(
            data=item, dataset_name="ds", user=USER, node_set=["project"]
        )
        row = await _only_row(engine)

    # The request's first, then the part's, without repeats.
    assert json.loads(row.node_set) == ["project", "kind:lesson"]
    assert row.external_metadata["node_set"] == ["project", "kind:lesson"]
    assert row.importance_weight == 0.8
