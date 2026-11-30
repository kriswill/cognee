"""Improve tickets: a handle on an improve run its requester can check later.

Improves on one dataset take turns: each holds the dataset's lock for its
whole run, so a request can wait behind others for longer than any HTTP
client waits. A caller that asks for ``run_in_background`` gets the run's
``operation_id`` back at once, as a ticket, and reads the run's state with it
(``GET /api/v1/improve/{operation_id}``) instead of holding a request open.

The register lives in this process. The run's ``pipeline_runs`` row is
written only when it finishes, so a queued or running run is known here and
nowhere else; a finished one is in the table as well, and the register keeps
it for an hour. A run the process lost in a restart is in neither, and its
ticket reads as unknown: the requester asks again.
"""

import time
from dataclasses import dataclass
from uuid import UUID

from .result import ImproveResult

# A finished run stays readable here this long; after that its row answers.
KEEP_FINISHED_SECONDS = 3600
# Ceiling on the register. Unfinished runs are never dropped; finished ones
# go oldest first.
MAX_TICKETS = 1000


@dataclass
class _Ticket:
    result: ImproveResult
    user_id: UUID | None
    issued_at: float
    finished_at: float | None = None


_tickets: dict[UUID, _Ticket] = {}


def issue_ticket(result: ImproveResult, user_id: UUID | None) -> None:
    """Register a run under its ``operation_id`` for its requester."""
    if result.operation_id is None:
        return
    _prune()
    _tickets[result.operation_id] = _Ticket(result, user_id, time.monotonic())


def find_ticket(operation_id: UUID) -> tuple[ImproveResult, UUID | None] | None:
    """The run and the user who asked for it, while this process holds it."""
    _prune()
    ticket = _tickets.get(operation_id)
    if ticket is None:
        return None
    return ticket.result, ticket.user_id


def _prune() -> None:
    now = time.monotonic()
    for ticket in _tickets.values():
        if ticket.finished_at is None and ticket.result.finished:
            ticket.finished_at = now
    expired = [
        key
        for key, ticket in _tickets.items()
        if ticket.finished_at is not None and now - ticket.finished_at > KEEP_FINISHED_SECONDS
    ]
    for key in expired:
        del _tickets[key]
    if len(_tickets) > MAX_TICKETS:
        finished = sorted(
            (ticket.finished_at, key)
            for key, ticket in _tickets.items()
            if ticket.finished_at is not None
        )
        for _, key in finished[: len(_tickets) - MAX_TICKETS]:
            del _tickets[key]


def clear_tickets() -> None:
    """Forget every ticket (tests)."""
    _tickets.clear()
