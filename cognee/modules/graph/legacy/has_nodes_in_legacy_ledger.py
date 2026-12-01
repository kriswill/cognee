from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from cognee.context_global_variables import backend_access_control_enabled
from cognee.infrastructure.databases.graph import get_graph_engine
from cognee.infrastructure.databases.relational import with_async_session
from cognee.modules.graph.models import Node

from .GraphRelationshipLedger import GraphRelationshipLedger

BATCH_SIZE = 1000


async def has_nodes_in_legacy_ledger(nodes: list[Node]):
    node_ids = [node.slug for node in nodes]

    # The ledger is read in a session of its own that closes before the graph
    # is asked to confirm the nodes, so no pooled connection is held, idle in
    # transaction, across the graph read.
    legacy_nodes = await _legacy_ledger_nodes(node_ids)

    if len(legacy_nodes) == 0:
        return [False for __ in nodes]

    if backend_access_control_enabled():
        confirmed_nodes = await confirm_nodes_in_graph(legacy_nodes)
        return [node_id in confirmed_nodes for node_id in node_ids]
    else:
        found_ids = set()
        for __, node_id in legacy_nodes:
            found_ids.add(node_id)

        return [node_id in found_ids for node_id in node_ids]


@with_async_session
async def _legacy_ledger_nodes(node_ids: list, session: AsyncSession) -> list:
    legacy_nodes = []
    for start_index in range(0, len(node_ids), BATCH_SIZE):
        node_id_batch = node_ids[start_index : start_index + BATCH_SIZE]
        query = (
            select(
                GraphRelationshipLedger.node_label,
                GraphRelationshipLedger.source_node_id,
            )
            .where(
                and_(
                    GraphRelationshipLedger.node_label.is_not(None),
                    GraphRelationshipLedger.deleted_at.is_(None),
                    GraphRelationshipLedger.source_node_id.in_(node_id_batch),
                    GraphRelationshipLedger.source_node_id
                    == GraphRelationshipLedger.destination_node_id,
                )
            )
            .distinct()
        )

        legacy_nodes.extend((await session.execute(query)).all())

    return legacy_nodes


async def confirm_nodes_in_graph(
    legacy_nodes: list[tuple[str, UUID]],
):
    graph_engine = await get_graph_engine()

    graph_nodes = await graph_engine.get_nodes([str(node[1]) for node in legacy_nodes])
    graph_nodes_by_id = {node["id"]: node for node in graph_nodes}

    confirmed_nodes = set()
    for __, node_id in legacy_nodes:
        if str(node_id) in graph_nodes_by_id:
            confirmed_nodes.add(node_id)

    return confirmed_nodes
