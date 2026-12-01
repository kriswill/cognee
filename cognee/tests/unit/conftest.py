"""Create the relational database once, before any unit test runs.

A number of unit directories open the SQLite database directly and none of
them creates it: api/ (test_live_events), modules/agents, modules/agent_memory
and modules/session_lifecycle at the time of writing. In a full-suite run the
first of them to execute created the database and the rest rode on it; the
moment the suite is sharded across jobs, a shard that starts with any of the
others fails with ``sqlite3.OperationalError: unable to open database file``
or ``no such table``. api/test_live_events fails even alone on a clean
checkout. One session-scoped fixture here makes every shard self-sufficient
by construction, instead of one copy per directory that happens to need it.

Cheap: SQLite in .cognee_system, migrations run in well under a second.
Tests that never touch the relational database are unaffected.
"""

import asyncio
import logging
import os
from contextlib import ExitStack
from unittest.mock import patch

import pytest

from cognee.tests.utils.keyless_gate_targets import (
    KEYLESS_GATE_PACKAGE_TARGETS,
    KEYLESS_GATE_PATCH_TARGETS,
)

logger = logging.getLogger(__name__)

# The unit suite needs no credentials (cognee/tests/README.md), so cognify's
# extractor must not depend on whether the machine running it has an LLM key.
# With none, "auto" resolved to gliner_demo, which tried to install its runtime
# and has no dry-run estimate, under tests about something else entirely. The
# tests mock the LLM extractor's calls. An explicit value in the environment
# wins; a test of the "auto" default clears the variable itself.
os.environ.setdefault("GRAPH_EXTRACTOR", "llm")


@pytest.fixture(autouse=True, scope="session")
def _relational_db_for_unit_tests():
    async def _run():
        from cognee.infrastructure.databases.relational import get_relational_engine
        from cognee.run_migrations import run_migrations

        try:
            await run_migrations()
        except Exception:
            logger.debug("Ignoring exception in _relational_db_for_unit_tests._run", exc_info=True)
            db_engine = get_relational_engine()
            await db_engine.create_database()
            await run_migrations()

    asyncio.run(_run())
    # The engine built above is process-global (@lru_cache) and bound to the
    # event loop asyncio.run() just closed. Drop the cache so per-test loops
    # get a fresh engine -- otherwise async tests that share it hit "Event
    # loop is closed" (GeneratorExit on Linux/macOS, a hang on Windows).
    from cognee.infrastructure.databases.relational.create_relational_engine import (
        create_relational_engine,
    )

    create_relational_engine.cache_clear()


@pytest.fixture(autouse=True)
def _operation_origin_starts_as_the_sdk():
    from cognee.modules.operations.origin import ORIGIN_SDK, operation_origin_scope

    with operation_origin_scope(ORIGIN_SDK):
        yield


@pytest.fixture(autouse=True)
def _keyless_gates_see_a_usable_llm(request):
    """Unit tests mock the LLM call itself; the keyless gates must not skip it.

    What the unit suite tests must not depend on whether the machine running it
    has an LLM key: without one, recall chose another search type. Every gate
    answers as it does with a usable key (and GRAPH_EXTRACTOR, above, keeps
    cognify off the keyless extractor). Tests of the gates and the keyless
    rerouting themselves opt out with ``@pytest.mark.real_llm_gates``, which
    also clears GRAPH_EXTRACTOR for them. Meta-tests keep the target lists
    synchronized with the product code's imports.
    """
    if request.node.get_closest_marker("real_llm_gates"):
        # A MonkeyPatch of its own, not the monkeypatch fixture: depending on
        # that fixture would undo it after this fixture's patches, so a test that
        # monkeypatched a patched gate would restore the mock for later tests.
        with pytest.MonkeyPatch.context() as env:
            env.delenv("GRAPH_EXTRACTOR", raising=False)
            yield
        return
    with ExitStack() as stack:
        for target in KEYLESS_GATE_PATCH_TARGETS:
            stack.enter_context(patch(target, return_value=True))
        for target, answer in KEYLESS_GATE_PACKAGE_TARGETS.items():
            stack.enter_context(patch(target, return_value=answer))
        yield


@pytest.fixture(autouse=True)
def _no_background_task_outlives_its_test():
    """Fail a test that leaves a registered background task unfinished.

    The registry is process-wide and each test gets its own event loop, so a task the
    test leaves behind can never finish once that loop closes: it stays counted by
    ``pending_background_tasks()`` and breaks whichever test later counts it, on
    whatever CI shard the split happens to put them together. Fail where it starts,
    and drop the task so it does not reach the next test. Drain the task in the test
    (``wait_for_background_tasks()``) or cancel it.
    """
    from cognee.infrastructure.background_tasks import _BACKGROUND_TASKS

    before = {task for task in _BACKGROUND_TASKS if not task.done()}
    yield
    leaked = {task for task in _BACKGROUND_TASKS if not task.done()} - before
    if leaked:
        _BACKGROUND_TASKS.difference_update(leaked)
        names = ", ".join(sorted(task.get_coro().__qualname__ for task in leaked))
        pytest.fail(f"Test left registered background task(s) unfinished: {names}")
