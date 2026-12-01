"""Resolving a pinned data_id reuses ingest_data's open session.

ingest_data looks up existing rows in one session and, for each item that
carries a data_id, called resolve_data_id, which opened a second session while
the first still held its pooled connection. Every add with pinned ids (an
improve's coding lessons, update(), code-repo remember, dlt) so needed two
connections at once, and enough of them together deadlocked the pool. These
tests run ingest_data on a real SQLite pool of ONE connection, where a second
connection can never be had.
"""

import importlib
import os
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from cognee.infrastructure.databases.relational.sqlalchemy.SqlAlchemyAdapter import (
    SQLAlchemyAdapter,
)
from cognee.modules.data.models import Data, Dataset
from cognee.modules.ingestion import StoredFile
from cognee.tasks.ingestion.data_item import DataItem

ingest_module = importlib.import_module("cognee.tasks.ingestion.ingest_data")
resolve_module = importlib.import_module("cognee.modules.data.methods.resolve_data_id")

USER = SimpleNamespace(id=uuid4(), tenant_id=None)
DATASET_ID = uuid4()


class _FakeFile:
    name = "/tmp/doc.txt"

    def read(self, *_):
        return b""

    def seek(self, *_):
        return 0

    def tell(self):
        return 0


class _FakeOpen:
    def __init__(self, *_a, **_k):
        pass

    async def __aenter__(self):
        return _FakeFile()

    async def __aexit__(self, *_):
        return False


async def _one_connection_engine():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        db_path = tmp.name
    engine = SQLAlchemyAdapter(
        f"sqlite+aiosqlite:///{db_path}",
        pool_args={"pool_size": 1, "max_overflow": 0, "pool_timeout": 2},
    )
    await engine.create_database()
    return engine, db_path


def _install_mocks(stack, engine):
    meta = {
        "name": "doc",
        "file_path": "/tmp/doc.txt",
        "mime_type": "text/plain",
        "extension": "txt",
        "content_hash": "hash-1",
        "file_size": 11,
    }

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
    # Both modules use the one-connection engine, so a second session opened
    # while ingest_data's is held would wait for the pool and time out.
    stack.enter_context(patch.object(ingest_module, "get_relational_engine", lambda: engine))
    stack.enter_context(patch.object(resolve_module, "get_relational_engine", lambda: engine))
    stack.enter_context(
        patch.object(
            ingest_module,
            "save_data_item_to_storage_detailed",
            AsyncMock(return_value=StoredFile(file_path="/tmp/doc.txt")),
        )
    )
    stack.enter_context(patch.object(ingest_module, "get_data_file_path", lambda p: p))
    stack.enter_context(patch.object(ingest_module, "open_data_file", _FakeOpen))
    stack.enter_context(
        patch.object(
            ingest_module,
            "data_item_to_text_file",
            AsyncMock(return_value=("/tmp/doc.txt", SimpleNamespace(loader_name="text_loader"))),
        )
    )
    stack.enter_context(patch.object(ingest_module.ingestion, "classify", lambda _f: classified))


async def _ingest(engine, pinned_id):
    dataset = Dataset(id=DATASET_ID, name="ds", owner_id=USER.id)
    with ExitStack() as stack:
        _install_mocks(stack, engine)
        return await ingest_module.ingest_data(
            data=[DataItem(data="hello world", data_id=pinned_id)],
            dataset_name="ds",
            user=USER,
            dataset_id=DATASET_ID,
            ctx=SimpleNamespace(dataset=dataset, user=USER),
        )


@pytest.mark.asyncio
@pytest.mark.timeout(60)
async def test_a_new_pinned_id_is_stored_on_a_one_connection_pool():
    engine, db_path = await _one_connection_engine()
    pinned_id = uuid4()
    try:
        rows = await _ingest(engine, pinned_id)

        assert [row.id for row in rows] == [pinned_id]
        async with engine.get_async_session() as session:
            stored = await session.get(Data, pinned_id)
            assert stored is not None and stored.dataset_id == DATASET_ID
    finally:
        await engine.engine.dispose()
        os.unlink(db_path)


@pytest.mark.asyncio
@pytest.mark.timeout(60)
async def test_a_legacy_pin_resolves_to_its_row_on_a_one_connection_pool():
    """A pin naming a row's legacy_id still lands on that row: the lookup the
    shared session now runs is the same exact-then-legacy resolution."""
    engine, db_path = await _one_connection_engine()
    legacy_id, row_id = uuid4(), uuid4()
    try:
        async with engine.get_async_session() as session:
            session.add(
                Data(
                    id=row_id,
                    legacy_id=legacy_id,
                    dataset_id=DATASET_ID,
                    owner_id=USER.id,
                    name="doc",
                    raw_data_location="/tmp/doc.txt",
                    extension="txt",
                    mime_type="text/plain",
                    content_hash="hash-1",
                )
            )
            await session.commit()

        rows = await _ingest(engine, legacy_id)

        assert [row.id for row in rows] == [row_id]
    finally:
        await engine.engine.dispose()
        os.unlink(db_path)
