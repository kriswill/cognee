"""What a relational engine's statements did lately, kept in memory for /health.

/health used to run ``SELECT 1`` on a pooled connection. With every connection
taken, it waited in line behind the requests holding them, up to the pool
timeout (360 s by default on PostgreSQL), so from outside a jammed pool looked
the same as a dead server. The health check now reads this record instead. It
takes no connection and answers at once.

The record only knows what the server's own traffic showed it: a database that
stops while nothing uses it reads as healthy until the next statement fails.
"""

import time
from dataclasses import dataclass

from sqlalchemy import event
from sqlalchemy.exc import InterfaceError, OperationalError

# A pool with every connection taken and no statement finished for this long is
# jammed: whoever holds the connections is waiting on something else.
STALL_SECONDS = 30.0
# How long a failed connection or statement counts against health while nothing
# has succeeded after it.
ERROR_SECONDS = 60.0


@dataclass(frozen=True)
class ActivityReading:
    healthy: bool
    details: str


def _is_database_failure(context) -> bool:
    """A lost or refused connection, or the server failing a statement.

    Not a statement the database rightly refused (a duplicate key, a syntax
    error): those are the caller's, and some callers expect them.
    """
    if context.is_disconnect:
        return True
    wrapped = context.sqlalchemy_exception
    if wrapped is None:
        # Not a driver error: an OSError from connecting, for one.
        return True
    return isinstance(wrapped, (OperationalError, InterfaceError))


class EngineActivity:
    """Listens to one async engine: when a statement last finished, when the
    database last failed, and how many pooled connections are taken."""

    def __init__(self, async_engine, clock=time.monotonic):
        self._pool = async_engine.sync_engine.pool
        self._clock = clock
        self.started_at = clock()
        self.last_statement_at: float | None = None
        self.last_failure_at: float | None = None
        self.last_failure: str | None = None
        event.listen(async_engine.sync_engine, "after_cursor_execute", self._statement_finished)
        event.listen(async_engine.sync_engine, "handle_error", self._statement_failed)

    def _statement_finished(self, *_args, **_kwargs) -> None:
        self.last_statement_at = self._clock()

    def _statement_failed(self, context) -> None:
        if _is_database_failure(context):
            self.last_failure_at = self._clock()
            self.last_failure = type(context.original_exception).__name__

    def pool_usage(self) -> tuple[int, int | None]:
        """Connections checked out, and the most the pool allows (None: no limit)."""
        checkedout = getattr(self._pool, "checkedout", None)
        if checkedout is None:
            # NullPool and StaticPool keep no count: nothing to run out of.
            return 0, None
        max_overflow = getattr(self._pool, "_max_overflow", 0)
        limit = None if max_overflow < 0 else self._pool.size() + max_overflow
        return checkedout(), limit

    def reading(self) -> ActivityReading:
        now = self._clock()
        in_use, limit = self.pool_usage()
        usage = (
            f"{in_use} of {limit} connections in use"
            if limit is not None
            else f"{in_use} connections in use"
        )
        last_ok = self.last_statement_at

        if limit is not None and in_use >= limit:
            quiet_for = now - (last_ok if last_ok is not None else self.started_at)
            if quiet_for >= STALL_SECONDS:
                return ActivityReading(
                    False,
                    f"Pool jammed: {usage}, and no statement has finished for {quiet_for:.0f} s",
                )

        failed_at = self.last_failure_at
        if (
            failed_at is not None
            and (last_ok is None or failed_at > last_ok)
            and now - failed_at < ERROR_SECONDS
        ):
            return ActivityReading(
                False,
                f"The database failed {now - failed_at:.0f} s ago ({self.last_failure}) "
                f"and no statement has succeeded since; {usage}",
            )

        if last_ok is None:
            return ActivityReading(True, f"No statement has finished yet; {usage}")
        return ActivityReading(True, f"Last statement finished {now - last_ok:.0f} s ago; {usage}")
