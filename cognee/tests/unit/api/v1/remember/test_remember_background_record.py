"""A background remember's record describes the finished work, not its launch.

The row used to be written when remember() returned: outcome "succeeded"
meant only "accepted", it never changed, its duration was the launch's and it
carried none of the tokens the add + cognify (+ improve) spent. Like
improve()'s background row, it is now written when that work ends.
"""

import asyncio
import importlib
from types import SimpleNamespace
from uuid import uuid4

import pytest

from cognee.modules.operations.usage_accumulator import get_active_operation_usage

# Users and datasets here are stand-ins that exist in no database, so entering a
# dataset's context, resolving it and reserving its runs are stubbed.
pytestmark = pytest.mark.usefixtures(
    "stub_dataset_context", "stub_session_dataset", "stub_run_reservation"
)

remember_module = importlib.import_module("cognee.api.v1.remember.remember")
record_module = importlib.import_module("cognee.modules.operations.record_operation")


@pytest.fixture(autouse=True)
def _no_db_setup(monkeypatch):
    async def _noop_setup():
        return None

    monkeypatch.setattr("cognee.modules.engine.operations.setup.setup", _noop_setup)


@pytest.fixture
def rows(monkeypatch):
    """The operation rows remember writes, as (name, outcome, error class, tokens in)."""
    written = []

    async def fake_write(context, started_at, outcome, error_class, error_message):
        written.append((context.operation_name, outcome, error_class, context.usage.tokens_in))

    monkeypatch.setattr(record_module, "_write_operation_row", fake_write)
    return written


def _cognify_returning(status):
    async def fake_cognify(*args, **kwargs):
        get_active_operation_usage().add(120, 30)
        return {
            uuid4(): SimpleNamespace(
                status=status, pipeline_run_id=uuid4(), dataset_id=uuid4(), payload=None
            )
        }

    return fake_cognify


async def _remember(monkeypatch, cognify):
    async def fake_add(*args, **kwargs):
        return None

    monkeypatch.setattr("cognee.api.v1.add.add", fake_add)
    monkeypatch.setattr("cognee.api.v1.cognify.cognify", cognify)
    return await remember_module.remember(
        "note",
        dataset_id=uuid4(),
        run_in_background=True,
        self_improvement=False,
        user=SimpleNamespace(id=uuid4()),
    )


@pytest.mark.asyncio
async def test_the_row_is_written_when_the_work_ends(monkeypatch, rows):
    release = asyncio.Event()
    finish = _cognify_returning("PipelineRunCompleted")

    async def slow_cognify(*args, **kwargs):
        await release.wait()
        return await finish(*args, **kwargs)

    result = await _remember(monkeypatch, slow_cognify)
    assert rows == []  # launched, not finished: nothing says "succeeded" yet

    release.set()
    await result._task
    assert rows == [("remember", "succeeded", None, 120)]


@pytest.mark.asyncio
async def test_a_failed_cognify_fails_the_row(monkeypatch, rows):
    result = await _remember(monkeypatch, _cognify_returning("PipelineRunErrored"))
    await result._task
    assert result.status == "errored"
    assert rows == [("remember", "failed", None, 120)]


@pytest.mark.asyncio
async def test_a_raised_failure_names_its_class(monkeypatch, rows):
    async def broken_cognify(*args, **kwargs):
        raise LookupError("no such dataset")

    result = await _remember(monkeypatch, broken_cognify)
    await result._task
    assert rows == [("remember", "failed", "LookupError", 0)]


@pytest.mark.asyncio
async def test_a_run_cancelled_before_it_starts_still_gets_its_row(monkeypatch, rows):
    async def fake_cognify(*args, **kwargs):  # never reached
        raise AssertionError

    result = await _remember(monkeypatch, fake_cognify)
    result._task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await result._task
    for _ in range(3):
        await asyncio.sleep(0)
    assert rows == [("remember", "failed", "CancelledError", 0)]


@pytest.mark.asyncio
async def test_a_run_cancelled_before_it_starts_closes_its_reserved_runs(monkeypatch, rows):
    """The add and cognify runs are recorded as started before the task runs. One that
    never took its first step left them open, and the dataset read as processing
    until the server restarted."""
    closed = []

    async def fail_unstarted(reserved_runs, error):
        closed.append((len(reserved_runs), type(error).__name__))

    monkeypatch.setattr(remember_module, "fail_unstarted_runs", fail_unstarted)

    async def fake_cognify(*args, **kwargs):  # never reached
        raise AssertionError

    result = await _remember(monkeypatch, fake_cognify)
    result._task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await result._task
    for _ in range(3):
        await asyncio.sleep(0)
    assert closed == [(2, "CancelledError")]
    assert rows == [("remember", "failed", "CancelledError", 0)]


@pytest.mark.asyncio
async def test_a_run_cancelled_midway_gets_one_row(monkeypatch, rows):
    started = asyncio.Event()

    async def hanging_cognify(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    result = await _remember(monkeypatch, hanging_cognify)
    await started.wait()
    result._task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await result._task
    for _ in range(3):
        await asyncio.sleep(0)
    assert rows == [("remember", "failed", "CancelledError", 0)]
