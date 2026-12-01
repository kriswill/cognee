"""/health answers without taking a database connection.

It used to run SELECT 1 on a pooled connection, so while every connection was
held it queued behind them until the pool timeout (360 s on PostgreSQL), and a
jammed server looked the same as a dead one. The relational check now reads the
engine's in-memory record of recent statements (activity.py), every component
check has a time limit, and /health/live touches nothing.
"""

import asyncio
import time
from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from cognee.api.v1.health import health as health_module
from cognee.api.v1.health.health import HealthChecker, HealthStatus
from cognee.api.v1.health.routers.get_health_router import get_health_router
from cognee.infrastructure.databases.relational import activity as activity_module
from cognee.infrastructure.databases.relational.sqlalchemy.SqlAlchemyAdapter import (
    SQLAlchemyAdapter,
)


@pytest_asyncio.fixture
async def one_connection_adapter(tmp_path):
    adapter = SQLAlchemyAdapter(
        f"sqlite+aiosqlite:///{tmp_path}/health.db",
        pool_args={"pool_size": 1, "max_overflow": 0, "pool_timeout": 2},
    )
    try:
        yield adapter
    finally:
        await adapter.engine.dispose()


def _as_relational_engine(adapter):
    return patch(
        "cognee.infrastructure.databases.relational.get_relational_engine.get_relational_engine",
        return_value=adapter,
    )


@pytest.mark.asyncio
async def test_a_finished_statement_reads_healthy_with_the_pool_use(one_connection_adapter):
    async with one_connection_adapter.get_async_session() as session:
        await session.execute(text("SELECT 1"))

    reading = one_connection_adapter.activity.reading()
    assert reading.healthy
    assert "0 of 1 connections in use" in reading.details
    assert reading.details.startswith("Last statement finished")


@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_the_check_takes_no_connection_and_names_a_jammed_pool(one_connection_adapter):
    """The only connection is held and nothing finishes: the check answers at once,
    and once the pool has been full and quiet for the stall time, says it is jammed."""
    with (
        _as_relational_engine(one_connection_adapter),
        patch.object(activity_module, "STALL_SECONDS", 0.3),
    ):
        async with one_connection_adapter.get_async_session() as holder:
            await holder.execute(text("SELECT 1"))  # checks out the only connection

            started = time.monotonic()
            busy = await HealthChecker().check_relational_db()
            assert time.monotonic() - started < 1
            assert busy.status == HealthStatus.HEALTHY
            assert "1 of 1 connections in use" in busy.details

            await asyncio.sleep(0.4)
            jammed = await HealthChecker().check_relational_db()
            assert jammed.status == HealthStatus.UNHEALTHY
            assert jammed.details.startswith("Pool jammed: 1 of 1 connections in use")

        recovered = await HealthChecker().check_relational_db()
        assert recovered.status == HealthStatus.HEALTHY


@pytest.mark.asyncio
async def test_a_database_failure_reads_unhealthy_until_a_statement_succeeds(
    one_connection_adapter,
):
    async with one_connection_adapter.get_async_session() as session:
        with pytest.raises(OperationalError):
            await session.execute(text("SELECT * FROM no_such_table"))

    failed = one_connection_adapter.activity.reading()
    assert not failed.healthy
    assert "OperationalError" in failed.details

    async with one_connection_adapter.get_async_session() as session:
        await session.execute(text("SELECT 1"))
    assert one_connection_adapter.activity.reading().healthy


@pytest.mark.asyncio
async def test_a_statement_the_database_rightly_refused_is_not_a_failure(one_connection_adapter):
    async with one_connection_adapter.get_async_session() as session:
        await session.execute(text("CREATE TABLE once (id INTEGER PRIMARY KEY)"))
        await session.execute(text("INSERT INTO once VALUES (1)"))
        with pytest.raises(IntegrityError):
            await session.execute(text("INSERT INTO once VALUES (1)"))

    assert one_connection_adapter.activity.reading().healthy


def test_liveness_runs_no_checks():
    app = FastAPI()
    app.include_router(get_health_router(), prefix="/health")
    with patch.object(
        health_module.health_checker,
        "get_health_status",
        side_effect=AssertionError("/health/live must not run component checks"),
    ):
        response = TestClient(app).get("/health/live")

    assert response.status_code == 200
    assert response.json()["status"] == "alive"


@pytest.mark.asyncio
@pytest.mark.timeout(30)
async def test_a_component_check_that_hangs_is_cut_off():
    async def never_answers(self):
        await asyncio.Event().wait()

    async def healthy(self):
        return health_module.ComponentHealth(
            status=HealthStatus.HEALTHY, provider="test", response_time_ms=0, details="ok"
        )

    with (
        patch.object(health_module, "CHECK_TIMEOUT_SECONDS", 0.2),
        patch.object(HealthChecker, "check_graph_db", never_answers),
        patch.object(HealthChecker, "check_relational_db", healthy),
        patch.object(HealthChecker, "check_vector_db", healthy),
        patch.object(HealthChecker, "check_file_storage", healthy),
    ):
        started = time.monotonic()
        status = await HealthChecker().get_health_status()

    assert time.monotonic() - started < 2
    assert status.status == HealthStatus.UNHEALTHY
    assert status.components["graph_db"].details == "No answer within 0.2 s"
    assert status.components["relational_db"].status == HealthStatus.HEALTHY
