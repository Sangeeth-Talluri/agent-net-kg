"""MCP server: the graph as tools for AI assistants.

Exposes the troubleshooting queries as MCP tools, so Claude Code,
Cursor, and any MCP client can ask the graph directly instead of
reading the README:

- blast_radius: what depends (transitively) on this node?
- bridge_path: which network path carries this service dependency?
- bgp_flaps: which BGP peers are flapping, and what do they carry?
- spof: which sites have exactly one WAN circuit?
- what_changed: which changes are linked to this incident?
- troubleshoot: the full rule-based agent for a symptom in plain words.

Run it (stdio transport — add it to your MCP client config)::

    kg-mcp
    KG_BACKEND=memory KG_CONNECTORS=demo kg-mcp   # zero-dependency demo
    KG_BACKEND=neo4j KG_CONNECTORS=netbox,meraki kg-mcp  # your real graph

For the memory backend the server loads discovery at startup; for
FalkorDB/Neo4j it queries the live graph.
"""

from __future__ import annotations

import sys

from mcp.server.mcpserver import MCPServer

from agent.troubleshoot import troubleshoot as _troubleshoot

from . import queries as q
from .config import Config
from .discovery import run_discovery
from .loader import load_topology
from .store import GraphStore, get_store


def create_server(store: GraphStore) -> MCPServer:
    """Build the MCP server with tools bound to this graph store."""
    mcp = MCPServer("agent-net-kg")

    @mcp.tool()
    def blast_radius(node_id: str) -> dict:
        """What depends (transitively) on this node? Returns the full
        chain and, separately, the business services in it."""
        return q.blast_radius(store, node_id)

    @mcp.tool()
    def bridge_path(dependency_id: str) -> list[dict]:
        """THE bridge query: which network path carries this service
        dependency, and what is on it (with each hop's status)?"""
        return q.bridge_path(store, dependency_id)

    @mcp.tool()
    def bgp_flaps() -> list[dict]:
        """Flapping BGP peers and the prefixes they carry."""
        return q.bgp_flaps(store)

    @mcp.tool()
    def spof() -> list[dict]:
        """Sites with exactly one WAN circuit — the outage list."""
        return q.single_points_of_failure(store)

    @mcp.tool()
    def what_changed(incident_id: str) -> list[dict]:
        """Changes linked to an incident (causedBy)."""
        return q.what_changed(store, incident_id)

    @mcp.tool()
    def troubleshoot(symptom: str) -> dict:
        """Troubleshoot a symptom in plain words (e.g. 'checkout
        latency'): find the service, cross the bridge to the network
        path, check hop health, and recommend a fix with evidence."""
        return _troubleshoot(store, symptom)

    return mcp


def main() -> None:
    config = Config.from_env()
    store = get_store(config)
    if config.backend == "memory":
        load_topology(store, run_discovery(config))
    server = create_server(store)
    # stderr, not stdout: stdout is the MCP protocol channel.
    print(
        "agent-net-kg MCP server: "
        f"backend={config.backend} connectors={','.join(config.connectors)}",
        file=sys.stderr, flush=True,
    )
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
