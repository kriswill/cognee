"""Subprocess graph ownership under cache pressure.

Three Ladybug stores share an engine cache of size two, against the real
worker process and its real file lock. The worker's open retry is switched
off, so two workers overlapping on one database file fail at once instead
of being absorbed by the retry.
"""

import asyncio
import gc
import importlib
import multiprocessing
import os
import sys
import threading
import time

import pytest

from cognee.infrastructure.databases.graph.ladybug.adapter import LadybugAdapter
from cognee.infrastructure.databases.utils.closing_lru_cache import evict_and_close_idle_all

graph = importlib.import_module("cognee.infrastructure.databases.graph.get_graph_engine")

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="explicit worker spawn deadlocks intermittently on Windows (SDK-540)",
)

STEP_SECONDS = 20
# The reopen runs on a worker thread; the loop may only lose scheduling noise.
MAX_LOOP_STALL_SECONDS = 0.25
HELD = "RETURN 'held'"
COUNT = "MATCH (p:Probe) RETURN count(p)"


def live_children():
    return {child.pid for child in multiprocessing.active_children()}


class Ledger:
    """Who owns each database file, checked every time a worker opens one."""

    def __init__(self, monkeypatch):
        self.before = live_children()
        self.owner = {}
        self.opens = []
        self.violations = []
        self._opening = set()
        self._lock = threading.Lock()
        original = LadybugAdapter.create_subprocess

        def observe_open(**kwargs):
            path = os.path.realpath(kwargs["db_path"])
            name = os.path.basename(path)
            with self._lock:
                previous = self.owner.get(path)
                if previous in live_children():
                    self.violations.append(f"{name}: opened while worker {previous} owns it")
                if path in self._opening:
                    self.violations.append(f"{name}: two opens at once")
                self._opening.add(path)
            try:
                adapter = original(**kwargs)
            finally:
                with self._lock:
                    self._opening.discard(path)
            pid = adapter._session.pid
            with self._lock:
                if pid in self.before or pid not in live_children():
                    self.violations.append(f"{name}: worker {pid} is not a new live child")
                self.owner[path] = pid
                self.opens.append(name)
            return adapter

        monkeypatch.setattr(LadybugAdapter, "create_subprocess", staticmethod(observe_open))

    def count(self, name):
        return self.opens.count(f"{name}.lbug")

    def pid(self, path):
        return self.owner[os.path.realpath(path)]


class Gate:
    """Holds the next ``HELD`` query inside the adapter until released, so a
    query is in flight for exactly as long as the test needs it to be."""

    def __init__(self, monkeypatch):
        from cognee.infrastructure.databases.graph.kuzu.subprocess.proxy import (
            RemoteKuzuConnection,
        )

        self.entered = threading.Event()
        self.release = threading.Event()
        original = RemoteKuzuConnection.execute

        def execute(connection, query, params=None):
            if query == HELD:
                self.entered.set()
                self.release.wait(STEP_SECONDS)
            return original(connection, query, params)

        monkeypatch.setattr(RemoteKuzuConnection, "execute", execute)

    async def hold(self, target):
        """Start a held query on ``target`` and return once it is in flight."""
        self.entered.clear()
        self.release.clear()
        task = asyncio.create_task(target.query(HELD))
        assert await asyncio.to_thread(self.entered.wait, STEP_SECONDS)
        return task


class LoopStall:
    """Longest time the event loop went without running a ready callback."""

    def __init__(self):
        self.worst = 0.0
        self._task = None

    async def _beat(self):
        while True:
            started = time.monotonic()
            await asyncio.sleep(0.005)
            self.worst = max(self.worst, time.monotonic() - started - 0.005)

    async def __aenter__(self):
        self._task = asyncio.create_task(self._beat())
        await asyncio.sleep(0)
        return self

    async def __aexit__(self, *exc):
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)


@pytest.mark.asyncio
async def test_ladybug_reopens_under_pressure_with_a_retained_idle_handle(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBPROCESS_OPEN_LOCK_RETRIES", "0")
    factory = graph._create_graph_engine
    factory.cache_clear()
    await factory.cache_await_closed()
    monkeypatch.setattr(factory.cache_info.__self__, "_maxsize", 2)
    ledger = Ledger(monkeypatch)
    gate = Gate(monkeypatch)

    stores = tmp_path / "stores"
    stores.mkdir()
    alias_dir = tmp_path / "alias"
    alias_dir.symlink_to(stores, target_is_directory=True)

    def config(name, directory=stores, **overrides):
        settings = dict(
            graph_database_provider="ladybug",
            graph_file_path=str(directory / f"{name}.lbug"),
            graph_database_name=name,
            graph_database_subprocess_enabled=True,
            kuzu_num_threads=1,
            kuzu_buffer_pool_size=64 * 1024 * 1024,
        )
        return {**settings, **overrides}

    def handle(name, directory=stores, **overrides):
        return graph._GraphEngineHandle(config(name, directory, **overrides))

    def step(awaitable):
        return asyncio.wait_for(awaitable, timeout=STEP_SECONDS)

    def sweep():
        # The idle reaper runs on its own thread, away from the request loop.
        return asyncio.to_thread(evict_and_close_idle_all, 0)

    a, b, c = [handle(name) for name in ("a", "b", "c")]
    a_again = handle("a")
    a_alias = handle("a", alias_dir)
    a_tuned = handle("a", kuzu_buffer_pool_size=96 * 1024 * 1024)
    rows = {"a": 0, "b": 0, "c": 0}
    next_id = iter(range(1, 10_000))

    def write(target, name):
        rows[name] += 1
        return target.query(f"CREATE (:Probe {{id: {next(next_id)}}})")

    async def expect_counts():
        for name, target in (("a", a), ("b", b), ("c", c)):
            assert await step(target.query(COUNT)) == [(rows[name],)], name

    try:
        # --- The original regression: a retained idle handle on an evicted store.
        for name, target in (("a", a), ("b", b), ("c", c)):
            await step(target._ensure_initialized())
            await step(target.query("CREATE NODE TABLE Probe(id INT64, PRIMARY KEY(id))"))
            await step(write(target, name))
        # a is deliberately still strongly referenced but no operation owns it.
        assert factory.cache_info().currsize == 2
        assert ledger.opens == ["a.lbug", "b.lbug", "c.lbug"]

        async with LoopStall() as stall:
            await step(a_again._ensure_initialized())
        assert ledger.count("a") == 2
        assert stall.worst < MAX_LOOP_STALL_SECONDS, f"event loop stalled {stall.worst:.3f}s"

        # --- One owner per canonical path: a symlinked spelling is the same store.
        await step(a_alias._ensure_initialized())
        assert ledger.count("a") == 2
        assert a_alias._pinned is a_again._pinned

        # --- Concurrent reads and writes over three stores with two slots.
        for _ in range(3):
            results = await step(
                asyncio.gather(
                    a.query(COUNT),
                    write(a_again, "a"),
                    write(a_alias, "a"),
                    write(b, "b"),
                    b.query("RETURN 3"),
                    write(c, "c"),
                    c.query("RETURN 4"),
                )
            )
            assert results[4] == [(3,)] and results[6] == [(4,)]
            await expect_counts()

        # --- Different tunables for the same file retire the first worker.
        opened = ledger.count("a")
        await step(a_tuned._ensure_initialized())
        assert ledger.count("a") == opened + 1
        assert await step(a_tuned.query(COUNT)) == [(rows["a"],)]
        await step(write(a, "a"))
        assert ledger.count("a") == opened + 2

        # --- A query in flight keeps its worker through eviction pressure and TTL.
        await step(a.query(COUNT))
        owner, opened = ledger.pid(stores / "a.lbug"), ledger.count("a")
        slow = await gate.hold(a)
        await step(b.query(COUNT))
        await step(c.query(COUNT))
        await step(sweep())
        assert not slow.done()
        assert owner in live_children()
        gate.release.set()
        assert await step(slow) == [("held",)]
        assert (ledger.pid(stores / "a.lbug"), ledger.count("a")) == (owner, opened)

        # --- Cancelling a query mid-flight leaves the store usable.
        cancelled = await gate.hold(b)
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        await step(sweep())
        gate.release.set()
        await step(write(b, "b"))
        await expect_counts()

        # --- Cancelling the requester of a reopen neither loses nor doubles the worker.
        await step(sweep())
        opened = ledger.count("c")
        reopen = asyncio.create_task(c._ensure_initialized())
        await asyncio.sleep(0.01)
        reopen.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reopen
        await step(write(c, "c"))
        assert ledger.count("c") == opened + 1

        # --- A close driven from another event loop, then an immediate reopen here.
        key = graph._resolve_graph_engine_args(config("a"))
        await step(a.query(COUNT))
        opened = ledger.count("a")

        async def close_on_foreign_loop():
            return factory.cache_evict_and_close(*key)

        assert await asyncio.to_thread(lambda: asyncio.run(close_on_foreign_loop()))
        await step(write(a_again, "a"))
        assert ledger.count("a") == opened + 1

        # --- TTL sweeps racing live traffic.
        for _ in range(4):
            await step(
                asyncio.gather(
                    sweep(),
                    write(a, "a"),
                    a_alias.query(COUNT),
                    write(b, "b"),
                    write(c, "c"),
                    sweep(),
                )
            )
        await step(sweep())
        await step(factory.cache_await_closed())
        assert live_children() == ledger.before
        await expect_counts()
        await step(factory.cache_await_closed())
        assert len(live_children() - ledger.before) <= 2
    finally:
        del a, a_again, a_alias, a_tuned, b, c
        factory.cache_clear()
        gc.collect()
        await factory.cache_await_closed()
    assert ledger.violations == []
    assert live_children() == ledger.before
