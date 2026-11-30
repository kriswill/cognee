"""An improve request returns its run's ticket, which reads the run's state later.

Improves on one dataset take turns on its lock, so a request can wait longer
than any client holds a connection. A caller asks with run_in_background, gets
the run's operation_id back at once, and reads GET /v1/improve/{operation_id}
until the run is finished, instead of timing out and asking again.
"""

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import cognee.api.v1.improve.routers.get_improve_router
from cognee.modules.improve import tickets as tickets_module
from cognee.modules.improve.result import ImproveResult, StageResult
from cognee.modules.improve.tickets import clear_tickets, find_ticket, issue_ticket
from cognee.modules.users.methods import get_authenticated_user

from .conftest import FakeStage

# The routers package re-exports the function under its submodule's name.
router_module = sys.modules["cognee.api.v1.improve.routers.get_improve_router"]


@pytest.fixture(autouse=True)
def _empty_register():
    clear_tickets()
    yield
    clear_tickets()


async def _settle():
    for _ in range(10):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_a_background_request_gets_a_ticket_that_follows_its_run(harness):
    gate = asyncio.Event()

    async def slow(_inputs):
        await gate.wait()
        return StageResult.completed("slow", items=1)

    harness.use_stages([FakeStage("slow", run=slow, calls=[]), FakeStage("after", calls=[])])
    holder = await harness.improve(session_ids=["chat_1"], run_in_background=True)
    await _settle()
    queued = await harness.improve(session_ids=["chat_2"], run_in_background=True)
    await _settle()

    assert holder.operation_id == harness.operations[0].operation_id
    assert queued.operation_id == harness.operations[1].operation_id
    assert find_ticket(holder.operation_id) == (holder, harness.user.id)
    # The holder has the dataset's lock and is inside its first stage; the
    # other waits for the lock, so it has not started.
    assert holder.started and not queued.started

    gate.set()
    await holder.wait()
    await asyncio.wait_for(queued.wait(), 1)
    assert queued.started
    assert find_ticket(queued.operation_id)[0].status == "completed"


@pytest.mark.asyncio
async def test_a_foreground_run_is_readable_by_its_ticket_too(harness):
    harness.use_stages([FakeStage("one", calls=[])])
    result = await harness.improve()
    assert result.finished
    assert find_ticket(result.operation_id) == (result, harness.user.id)


def test_a_finished_run_leaves_the_register_after_an_hour(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(tickets_module.time, "monotonic", lambda: clock[0])
    running = ImproveResult(operation_id=uuid4(), finished=False)
    done = ImproveResult(operation_id=uuid4(), finished=True)
    issue_ticket(running, None)
    issue_ticket(done, None)

    assert find_ticket(done.operation_id) is not None  # finished, now timed
    clock[0] += tickets_module.KEEP_FINISHED_SECONDS + 1
    assert find_ticket(done.operation_id) is None
    assert find_ticket(running.operation_id) is not None  # never dropped unfinished


def _client(user):
    app = FastAPI()
    app.include_router(router_module.get_improve_router(), prefix="/api/v1/improve")
    app.dependency_overrides[get_authenticated_user] = lambda: user
    return TestClient(app)


def _user(superuser=False):
    return SimpleNamespace(id=uuid4(), is_superuser=superuser)


def test_the_route_reads_a_held_run_queued_running_and_finished():
    user = _user()
    client = _client(user)
    run = ImproveResult(operation_id=uuid4(), finished=False)
    issue_ticket(run, user.id)
    url = f"/api/v1/improve/{run.operation_id}"

    assert client.get(url).json()["state"] == "queued"
    run.mark_started()
    assert client.get(url).json()["state"] == "running"

    run.record(StageResult.errored("summary", RuntimeError("no delete permission")))
    run.finished = True
    body = client.get(url).json()
    assert (body["state"], body["outcome"]) == ("finished", "failed")
    assert [stage["stage"] for stage in body["result"]["stages"]] == ["summary"]


def test_a_run_the_process_no_longer_holds_answers_from_its_row(monkeypatch):
    user = _user()
    operation_id = uuid4()
    row = SimpleNamespace(
        user_id=user.id, outcome="succeeded", error_class=None, started_at=None, ended_at=None
    )
    monkeypatch.setattr(router_module, "_finished_improve_row", AsyncMock(return_value=row))

    body = _client(user).get(f"/api/v1/improve/{operation_id}").json()
    assert (body["state"], body["outcome"], body["result"]) == ("finished", "succeeded", None)


def test_an_unknown_or_foreign_ticket_is_not_found(monkeypatch):
    owner, stranger, admin = _user(), _user(), _user(superuser=True)
    run = ImproveResult(operation_id=uuid4(), finished=False)
    issue_ticket(run, owner.id)
    monkeypatch.setattr(router_module, "_finished_improve_row", AsyncMock(return_value=None))

    # Lost in a restart, or never issued: the requester asks again.
    assert _client(owner).get(f"/api/v1/improve/{uuid4()}").status_code == 404
    # Someone else's run reads exactly like an unknown one.
    assert _client(stranger).get(f"/api/v1/improve/{run.operation_id}").status_code == 404
    assert _client(admin).get(f"/api/v1/improve/{run.operation_id}").json()["state"] == "queued"
