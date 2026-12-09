"""Load a normalized Topology into the graph.

Everything is MERGE-based, so loading is idempotent: run it every 15
minutes from a scheduler and the graph converges on reality instead of
duplicating it. Node ids are globally unique, so relationships MATCH on
id alone.
"""

from __future__ import annotations

from .model import Topology
from .store import GraphStore

NODE_MERGE = "MERGE (n:{labels} {{id: $id}}) SET n += $props"

REL_MERGE = (
    "MATCH (a {{id: $start_id}}), (b {{id: $end_id}}) "
    "MERGE (a)-[r:{type}]->(b) SET r += $props"
)


def ensure_memory_loaded(config, store: GraphStore) -> None:
    """The memory backend lives only in this process: load the enabled
    connectors into it now, so query / troubleshoot / MCP see the graph.
    A no-op for FalkorDB/Neo4j, where the graph persists in the server."""
    if config.backend != "memory":
        return
    from .discovery import run_discovery

    load_topology(store, run_discovery(config))


def load_topology(store: GraphStore, topology: Topology) -> dict:
    """Write every node and relationship. Returns counts."""
    for node in topology.nodes:
        store.execute(
            NODE_MERGE.format(labels=":".join(node.all_labels())),
            {"id": node.id, "props": node.props},
        )
    loaded_rels = 0
    skipped_rels = 0
    known = topology.node_ids()
    for rel in topology.rels:
        if rel.start_id not in known or rel.end_id not in known:
            # A connector referenced an endpoint it did not emit
            # (e.g. an LLDP neighbor we have not inventoried yet).
            # Skip it; the next discovery run will fill the gap.
            skipped_rels += 1
            continue
        store.execute(
            REL_MERGE.format(type=rel.type),
            {
                "start_id": rel.start_id,
                "end_id": rel.end_id,
                "props": rel.props,
            },
        )
        loaded_rels += 1
    return {
        "nodes": len(topology.nodes),
        "relationships": loaded_rels,
        "skipped_relationships": skipped_rels,
    }
