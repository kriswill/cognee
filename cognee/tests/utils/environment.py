"""Skip markers for unit tests that need something outside the repository.

The unit suite needs no credentials and no services (cognee/tests/README.md),
and a missing extra or service skips a test rather than failing it. Most
modules that need an extra skip themselves with ``pytest.importorskip`` at the
top; these markers are for tests in modules whose other tests need nothing, and
for checks that take more than an import (a server that accepts a login).
"""

import asyncio
from functools import lru_cache
from importlib.util import find_spec

import pytest

TEST_POSTGRES = {
    "host": "localhost",
    "port": 5432,
    "user": "cognee",
    "password": "cognee",
    "database": "postgres",
}


def _module_available(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError):
        return False


@lru_cache(maxsize=1)
def postgres_accepts_test_login() -> bool:
    """Whether a PostgreSQL on localhost:5432 accepts the tests' cognee/cognee login.

    A port check alone is not enough: a machine can run its own PostgreSQL there
    (with other roles), and the tests then failed on authentication instead of
    skipping.
    """
    if not _module_available("asyncpg"):
        return False
    import asyncpg

    async def _try() -> bool:
        try:
            connection = await asyncpg.connect(**TEST_POSTGRES, timeout=2)
        except (OSError, asyncio.TimeoutError, asyncpg.PostgresError):
            return False
        await connection.close()
        return True

    try:
        return asyncio.run(_try())
    except RuntimeError:
        # Called with an event loop running: answer from a fresh thread's loop.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, _try()).result()


requires_instructor = pytest.mark.skipif(
    not _module_available("instructor"),
    reason="the legacy instructor adapters need the instructor extra",
)

requires_tracing = pytest.mark.skipif(
    not _module_available("opentelemetry.sdk"),
    reason="tracing needs the tracing extra (OpenTelemetry): pip install cognee[tracing]",
)


def requires_test_postgres():
    """A skip unless localhost:5432 accepts the tests' login. A function, so the
    connection is tried only when a module that needs it is collected."""
    return pytest.mark.skipif(
        not postgres_accepts_test_login(),
        reason="no PostgreSQL on localhost:5432 that accepts the test login cognee/cognee",
    )
