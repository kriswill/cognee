"""A row's own writer may replace it in place without "delete" on the dataset.

update() destroys a document's old memory before the new content replaces
it, which took "delete" on the dataset. The improve loop's session summary is
added by the session's own key and replaced in place on every later improve,
so for a key that may write but not delete it failed from its second
publication on. Replacing takes "write" plus either "delete" or ownership of
the row now, on both of update()'s paths. Deleting still takes "delete".
"""

import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

import cognee.api.v1.forget.forget
import cognee.modules.graph.methods.delete_data_nodes_and_edges
from cognee.api.v1.update import incremental
from cognee.api.v1.update.incremental import (
    IncrementalUpdateNotPossible,
    RefusalReason,
    incremental_update,
)
from cognee.infrastructure.databases.unified.provenance_delete_planner import (
    SourceRefRemovalResult,
)
from cognee.modules.chunking.TextChunker import TextChunker
from cognee.modules.data.exceptions.exceptions import UnauthorizedDataAccessError
from cognee.modules.users.exceptions import PermissionDeniedError

# The package __init__ files re-export functions under their submodules' names.
forget_module = sys.modules["cognee.api.v1.forget.forget"]
ddne_module = sys.modules["cognee.modules.graph.methods.delete_data_nodes_and_edges"]

pytestmark = pytest.mark.asyncio


class _Incremental:
    supports_incremental_chunk_updates = True


def _gate(monkeypatch, *, delete: bool, owner: bool):
    """Write granted; delete and ownership as given. Returns the ownership lookups."""

    async def _get_graph_engine():
        return _Incremental()

    async def _authorize(_user, dataset_id, permission):
        if permission == "delete" and not delete:
            raise PermissionDeniedError("no delete permission")
        return SimpleNamespace(id=dataset_id)

    owns = AsyncMock(return_value=owner)
    monkeypatch.setattr(incremental, "get_graph_engine", _get_graph_engine)
    monkeypatch.setattr(incremental, "get_authorized_dataset", _authorize)
    monkeypatch.setattr(incremental, "owns_data", owns)
    # Past the permission gate the row is looked up in the dataset; an empty
    # dataset ends the run there with a refusal, which proves the gate passed.
    monkeypatch.setattr(incremental, "get_dataset_data", AsyncMock(return_value=[]))
    return owns


async def test_the_row_owner_may_replace_it_without_delete(monkeypatch):
    owns = _gate(monkeypatch, delete=False, owner=True)
    user, data_id, dataset_id = SimpleNamespace(id=uuid4()), uuid4(), uuid4()

    with pytest.raises(IncrementalUpdateNotPossible) as refusal:
        await incremental_update(data_id, "text", dataset_id, user=user, chunker=TextChunker)

    assert refusal.value.reason is RefusalReason.NO_BASELINE
    owns.assert_awaited_once_with(user.id, data_id, dataset_id)


async def test_without_delete_another_users_row_is_denied(monkeypatch):
    _gate(monkeypatch, delete=False, owner=False)

    with pytest.raises(UnauthorizedDataAccessError):
        await incremental_update(
            uuid4(), "text", uuid4(), user=SimpleNamespace(id=uuid4()), chunker=TextChunker
        )


async def test_delete_on_the_dataset_needs_no_ownership(monkeypatch):
    owns = _gate(monkeypatch, delete=True, owner=False)

    with pytest.raises(IncrementalUpdateNotPossible):
        await incremental_update(
            uuid4(), "text", uuid4(), user=SimpleNamespace(id=uuid4()), chunker=TextChunker
        )

    owns.assert_not_called()


@asynccontextmanager
async def _operation(*_args, **_kwargs):
    yield SimpleNamespace(set_user=lambda _user: None, set_dataset=lambda _dataset: None)


async def test_owned_memory_forget_checks_ownership_before_dropping_anything():
    drop = AsyncMock()
    with (
        patch("cognee.modules.data.methods.owns_data", AsyncMock(return_value=False)),
        patch.object(forget_module, "_drop_data_memory", drop),
    ):
        with pytest.raises(UnauthorizedDataAccessError):
            await forget_module.forget_owned_data_memory(
                uuid4(), uuid4(), SimpleNamespace(id=uuid4())
            )
    drop.assert_not_called()


async def test_owned_memory_forget_drops_the_row_memory_as_its_owner():
    user, data_id, dataset_id = SimpleNamespace(id=uuid4()), uuid4(), uuid4()
    drop = AsyncMock(return_value={"status": "success"})
    with (
        patch("cognee.modules.data.methods.owns_data", AsyncMock(return_value=True)),
        patch.object(forget_module, "record_operation", _operation),
        patch.object(forget_module, "_drop_data_memory", drop),
    ):
        result = await forget_module.forget_owned_data_memory(data_id, dataset_id, user)

    assert result == {"status": "success"}
    drop.assert_awaited_once_with(data_id, dataset_id, user, owner_authorized=True)


async def test_graph_delete_skips_its_delete_check_only_for_an_authorized_owner():
    dataset_id, data_id, user_id = uuid4(), uuid4(), uuid4()
    denied = AsyncMock(side_effect=PermissionDeniedError("no delete permission"))
    with (
        patch.object(ddne_module, "get_user", AsyncMock(return_value=SimpleNamespace(id=user_id))),
        patch.object(ddne_module, "get_authorized_dataset", denied),
        patch.object(
            ddne_module,
            "try_delete_data_by_graph_provenance",
            AsyncMock(return_value=SourceRefRemovalResult()),
        ) as graph_delete,
    ):
        with pytest.raises(PermissionDeniedError):
            await ddne_module.delete_data_nodes_and_edges(dataset_id, data_id, user_id)
        graph_delete.assert_not_called()

        await ddne_module.delete_data_nodes_and_edges(
            dataset_id, data_id, user_id, owner_authorized=True
        )

    graph_delete.assert_awaited_once_with(dataset_id, data_id)
