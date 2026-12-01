from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from cognee.infrastructure.databases.relational import with_async_session
from cognee.modules.data.methods.get_unique_dataset_id import get_unique_dataset_id
from cognee.modules.data.models import Dataset
from cognee.modules.users.models import User


@with_async_session
async def create_dataset(dataset_name: str, user: User, session: AsyncSession) -> Dataset:
    owner_id = user.id

    # A dataset is found by its current name among the owner's datasets. The
    # name is a label: it can change, and nothing recomputes an id from it.
    dataset_query = (
        select(Dataset)
        .options(joinedload(Dataset.data))
        .filter(Dataset.name == dataset_name)
        .filter(Dataset.owner_id == owner_id)
        .filter(Dataset.tenant_id == user.tenant_id)
    )

    dataset = (await session.scalars(dataset_query)).first()

    if dataset is None:
        # The first id offered is derived from the name and owner, so that
        # concurrent creations of one new name collide and share one row.
        dataset_id = await get_unique_dataset_id(
            dataset_name=dataset_name, user=user, session=session
        )
        dataset = Dataset(
            id=dataset_id, name=dataset_name, data=[], owner_id=owner_id, tenant_id=user.tenant_id
        )

        session.add(dataset)

        try:
            await session.commit()
        except IntegrityError:
            # Concurrent calls race between the SELECT above and this INSERT
            # and, because the first id is deterministic, collide on the
            # primary key: another coroutine, worker, or process committed
            # this dataset first. Re-run the same owner/tenant-scoped query,
            # so the only row this can return is one the caller could have
            # read above.
            await session.rollback()
            dataset = (await session.scalars(dataset_query)).first()
            if dataset is not None:
                return dataset

            # No dataset has this name, but the derived id is taken: the
            # owner created a dataset under this name and renamed it since.
            # That dataset keeps its id and is never returned here; the new
            # one gets an id of its own. Any other conflict stays an error.
            taken = (
                await session.scalars(select(Dataset.id).filter(Dataset.id == dataset_id))
            ).first()
            if taken is None:
                raise

            dataset = Dataset(
                id=uuid4(), name=dataset_name, data=[], owner_id=owner_id, tenant_id=user.tenant_id
            )
            session.add(dataset)
            await session.commit()

    return dataset
