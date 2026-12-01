"""A relational engine whose pool holds ONE connection, for proving that code
never needs two pooled connections at once.

Code that opens a second session while its first still holds a connection
deadlocks a pool once enough callers do it together. On a pool of one, a single
caller is enough: the second session waits for a connection that never comes
back and fails after ``POOL_TIMEOUT_SECONDS`` with "QueuePool limit of size 1
overflow 0 reached".
"""

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

POOL_TIMEOUT_SECONDS = 2


def _clear_engine_caches() -> None:
    from cognee.infrastructure.databases.relational.config import get_relational_config
    from cognee.infrastructure.databases.relational.create_relational_engine import (
        create_relational_engine,
    )

    get_relational_config.cache_clear()
    create_relational_engine.cache_clear()


@asynccontextmanager
async def one_connection_relational_engine(tmp_path, monkeypatch) -> AsyncGenerator:
    """Make every module's ``get_relational_engine()`` a fresh SQLite engine in
    ``tmp_path`` with a one-connection pool, its tables created; restore after."""
    monkeypatch.setenv("DB_PROVIDER", "sqlite")
    monkeypatch.setenv("DB_PATH", str(tmp_path))
    monkeypatch.setenv("DB_NAME", "one_connection.db")
    monkeypatch.setenv(
        "POOL_ARGS",
        json.dumps({"pool_size": 1, "max_overflow": 0, "pool_timeout": POOL_TIMEOUT_SECONDS}),
    )
    _clear_engine_caches()

    from cognee.infrastructure.databases.relational import get_relational_engine

    engine = get_relational_engine()
    assert engine.engine.pool.size() == 1
    await engine.create_database()
    try:
        yield engine
    finally:
        await engine.engine.dispose()
        monkeypatch.undo()
        _clear_engine_caches()
