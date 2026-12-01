"""Walking the provenance ledger holds no pooled connection between pages.

iter_chained, iter_all and iter_live_with_prefix kept one session open across
``yield``, so its connection sat idle in transaction for the whole walk: through
a streamed /provenance/export download, and through the consumer's own lookups,
which needed a second connection at once (verify reads checksums every 500
entries). On a pool of one connection, a consumer that looks something up
between entries can only finish if the walk lets its connection go.
"""

import pytest
import pytest_asyncio
from sqlalchemy import text

from cognee.modules.provenance import storage
from cognee.modules.provenance.models import ProvenanceEntryRow
from cognee.tests.utils.one_connection_pool import one_connection_relational_engine

DATASET = "11111111-1111-1111-1111-111111111111"
ENTITY_IDS = [f"{DATASET}:node-{n}" for n in range(5)]


@pytest_asyncio.fixture
async def ledger(tmp_path, monkeypatch):
    async with one_connection_relational_engine(tmp_path, monkeypatch) as engine:
        async with engine.get_async_session() as session:
            for sequence_id, entity_id in enumerate(ENTITY_IDS, start=1):
                session.add(
                    ProvenanceEntryRow(
                        entity_id=entity_id,
                        entity_type="node",
                        activity_id="activity",
                        timestamp="2026-12-01T00:00:00+00:00",
                        sequence_id=sequence_id,
                        checksum=f"checksum-{sequence_id}",
                    )
                )
            await session.commit()
        yield engine


WALKS = {
    "iter_chained": lambda: storage.iter_chained(page_size=2),
    "iter_chained in a dataset": lambda: storage.iter_chained(page_size=2, dataset_id=DATASET),
    "iter_all": lambda: storage.iter_all(page_size=2),
    "iter_live_with_prefix": lambda: storage.iter_live_with_prefix(f"{DATASET}:", page_size=2),
}


@pytest.mark.asyncio
@pytest.mark.timeout(60)
@pytest.mark.parametrize("walk", WALKS, ids=list(WALKS))
async def test_a_consumer_can_query_between_entries(ledger, walk):
    seen = []
    async for item in WALKS[walk]():
        # What verify's checksum lookup does between entries: a session of its own.
        async with ledger.get_async_session() as session:
            await session.execute(text("SELECT 1"))
        seen.append(item if isinstance(item, str) else item.entity_id)

    assert seen == ENTITY_IDS
