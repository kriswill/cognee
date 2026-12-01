"""The legacy-ledger node check reads the ledger, then asks the graph, with no
pooled connection held across the graph read.

has_nodes_in_legacy_ledger took its session from @with_async_session for the
whole call, so under access control the session stayed open, idle in
transaction, while the graph engine confirmed the nodes (rollbacks and deletes
of data cognified before the graph ledger moved).
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio

import cognee.modules.graph.legacy.has_nodes_in_legacy_ledger as legacy_module
from cognee.modules.graph.legacy.GraphRelationshipLedger import GraphRelationshipLedger
from cognee.tests.utils.one_connection_pool import one_connection_relational_engine


@pytest_asyncio.fixture
async def engine(tmp_path, monkeypatch):
    async with one_connection_relational_engine(tmp_path, monkeypatch) as engine:
        yield engine


@pytest.mark.asyncio
@pytest.mark.timeout(60)
async def test_the_graph_is_asked_with_no_connection_checked_out(engine, monkeypatch):
    legacy, fresh = uuid4(), uuid4()
    async with engine.get_async_session() as session:
        session.add(
            GraphRelationshipLedger(
                source_node_id=legacy,
                destination_node_id=legacy,
                creator_function="legacy_cognify",
                node_label="Entity",
            )
        )
        await session.commit()

    checked_out_during_graph_read = []

    class Graph:
        async def get_nodes(self, node_ids):
            checked_out_during_graph_read.append(engine.engine.pool.checkedout())
            return [{"id": node_id} for node_id in node_ids]

    async def get_graph_engine():
        return Graph()

    monkeypatch.setattr(legacy_module, "backend_access_control_enabled", lambda: True)
    monkeypatch.setattr(legacy_module, "get_graph_engine", get_graph_engine)

    found = await legacy_module.has_nodes_in_legacy_ledger(
        [SimpleNamespace(slug=legacy), SimpleNamespace(slug=fresh)]
    )

    assert found == [True, False]
    assert checked_out_during_graph_read == [0]
