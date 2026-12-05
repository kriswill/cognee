"""Skip markers for unit tests that need something outside the repository.

The unit suite needs no credentials and no services (cognee/tests/README.md),
and a missing extra or service skips a test rather than failing it. Most
modules that need an extra skip themselves with ``pytest.importorskip`` at the
top; these markers are for tests in modules whose other tests need nothing, and
for checks that take more than an import (a server that accepts a login).
"""

import asyncio
import os
from functools import lru_cache
from importlib.util import find_spec

import pytest

# The PostgreSQL the tests that need one log in to (asyncpg.connect keywords;
# each caller names its database). The defaults are CI's service; the
# TEST_POSTGRES_* variables point the tests at another, such as the throwaway
# server devenv.nix starts. The integration tests already read TEST_POSTGRES_HOST.
TEST_POSTGRES = {
    "host": os.environ.get("TEST_POSTGRES_HOST", "localhost"),
    "port": int(os.environ.get("TEST_POSTGRES_PORT", "5432")),
    "user": os.environ.get("TEST_POSTGRES_USER", "cognee"),
    "password": os.environ.get("TEST_POSTGRES_PASSWORD", "cognee"),
}


def postgres_url(database: str) -> str:
    """An asyncpg SQLAlchemy URL for ``database`` on the tests' PostgreSQL."""
    pg = TEST_POSTGRES
    return (
        f"postgresql+asyncpg://{pg['user']}:{pg['password']}@{pg['host']}:{pg['port']}/{database}"
    )


def _module_available(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError):
        return False


@lru_cache(maxsize=1)
def postgres_accepts_test_login() -> bool:
    """Whether the tests' PostgreSQL (``TEST_POSTGRES``) accepts their login.

    A port check alone is not enough: a machine can run its own PostgreSQL there
    (with other roles), and the tests then failed on authentication instead of
    skipping.
    """
    if not _module_available("asyncpg"):
        return False
    import asyncpg

    async def _try() -> bool:
        try:
            connection = await asyncpg.connect(**TEST_POSTGRES, database="postgres", timeout=2)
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
    """A skip unless the tests' PostgreSQL accepts their login. A function, so the
    connection is tried only when a module that needs it is collected."""
    pg = TEST_POSTGRES
    return pytest.mark.skipif(
        not postgres_accepts_test_login(),
        reason=f"no PostgreSQL on {pg['host']}:{pg['port']} that accepts the test login "
        f"{pg['user']} (set TEST_POSTGRES_HOST, _PORT, _USER, _PASSWORD)",
    )
