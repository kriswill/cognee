"""Creating a dataset needs one pooled connection, not two.

create_dataset looks the name up in its session and, for a new name, called
get_unique_dataset_id, which opened a second session to check for a legacy id
while the first still held its connection. The first write to every new dataset
name so needed two connections at once. This test runs it on a real SQLite pool
of ONE connection, where a second connection can never be had.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio

from cognee.tests.utils.one_connection_pool import one_connection_relational_engine


@pytest_asyncio.fixture
async def one_connection_engine(tmp_path, monkeypatch):
    async with one_connection_relational_engine(tmp_path, monkeypatch) as engine:
        yield engine


@pytest.mark.asyncio
@pytest.mark.timeout(60)
async def test_a_new_dataset_is_created_on_a_one_connection_pool(one_connection_engine):
    from cognee.modules.data.methods.create_dataset import create_dataset
    from cognee.modules.data.methods.get_unique_dataset_id import get_unique_dataset_id

    user = SimpleNamespace(id=uuid4(), tenant_id=None)

    dataset = await create_dataset("brand-new", user)

    assert dataset.name == "brand-new"
    assert dataset.id == await get_unique_dataset_id("brand-new", user)
    again = await create_dataset("brand-new", user)
    assert again.id == dataset.id
