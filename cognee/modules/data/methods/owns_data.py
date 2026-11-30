from uuid import UUID

from sqlalchemy import select

from cognee.infrastructure.databases.relational import get_relational_engine

from ..models import Data


async def owns_data(user_id: UUID, data_id: UUID, dataset_id: UUID) -> bool:
    """Whether the row is in this dataset and this user added it (``Data.owner_id``).

    Rows are dataset-scoped, so the row's own ``dataset_id`` decides
    membership. A legacy row without one is not matched: ownership is never
    the rule for a row this cannot place in the dataset.
    """
    async with get_relational_engine().get_async_session() as session:
        found = await session.scalar(
            select(Data.id).where(
                Data.id == data_id,
                Data.dataset_id == dataset_id,
                Data.owner_id == user_id,
            )
        )
    return found is not None
