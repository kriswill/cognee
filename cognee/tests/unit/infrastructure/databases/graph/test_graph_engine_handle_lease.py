"""A graph engine handle never uses an exclusive engine it could not lease."""

import importlib

import pytest

from cognee.infrastructure.databases.utils.closing_lru_cache import ExclusiveResourceBusyError

graph = importlib.import_module("cognee.infrastructure.databases.graph.get_graph_engine")


class _NeverLeasable:
    """An engine that was evicted every time the handle resolved it."""

    def __init__(self, subprocess_mode):
        self._subprocess_mode = subprocess_mode
        self.calls = []

    def _leased_use(self):
        return None

    async def initialize(self):
        self.calls.append("initialize")

    async def query(self, text):
        self.calls.append(text)
        return []


def _handle(monkeypatch, engine):
    async def resolve(**_config):
        return engine

    monkeypatch.setattr(graph, "acreate_graph_engine", resolve)
    return graph._GraphEngineHandle({})


@pytest.mark.asyncio
async def test_handle_fails_busy_instead_of_using_an_unleased_exclusive_engine(monkeypatch):
    engine = _NeverLeasable(subprocess_mode=True)
    handle = _handle(monkeypatch, engine)
    with pytest.raises(ExclusiveResourceBusyError):
        await handle._ensure_initialized()
    with pytest.raises(ExclusiveResourceBusyError):
        await handle.query("RETURN 1")
    assert engine.calls == []


@pytest.mark.asyncio
async def test_handle_still_uses_an_unleased_ordinary_engine(monkeypatch):
    engine = _NeverLeasable(subprocess_mode=False)
    handle = _handle(monkeypatch, engine)
    await handle._ensure_initialized()
    await handle.query("RETURN 1")
    assert engine.calls == ["initialize", "RETURN 1"]
