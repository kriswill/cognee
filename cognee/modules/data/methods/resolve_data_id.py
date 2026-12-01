from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cognee.infrastructure.databases.relational import get_relational_engine
from cognee.modules.data.models import Data


async def resolve_data_id(
    dataset_id: UUID, data_id: UUID, session: AsyncSession | None = None
) -> UUID | None:
    """Resolve a caller-supplied data_id to the canonical row id in a dataset.

    Users hold data_ids in external mappings, so every id ever issued keeps
    resolving: the exact id wins (the normal case — ids are preserved through
    updates and by the backfill); on a miss, the id is matched against
    ``legacy_id`` — the recorded original of a row whose identity
    forked when a pre-refactor shared row was split per dataset. Within one
    dataset that fork target is unique, so the fallback is deterministic.

    Returns the canonical id, or None when the id is unknown in this dataset.

    A caller that holds a session passes it: opening a second one while the
    first holds a pooled connection needs two connections at once, and enough
    callers doing that together deadlock the pool.
    """
    if session is not None:
        return await _resolve(session, dataset_id, data_id)

    async with get_relational_engine().get_async_session() as own_session:
        return await _resolve(own_session, dataset_id, data_id)


async def _resolve(session: AsyncSession, dataset_id: UUID, data_id: UUID) -> UUID | None:
    exact = (
        await session.execute(
            select(Data.id).filter(Data.id == data_id, Data.dataset_id == dataset_id)
        )
    ).scalar_one_or_none()
    if exact:
        return exact

    return (
        await session.execute(
            select(Data.id).filter(Data.legacy_id == data_id, Data.dataset_id == dataset_id)
        )
    ).scalar_one_or_none()
