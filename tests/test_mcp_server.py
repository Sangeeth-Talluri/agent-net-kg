"""MCP server tests: tools are called through the MCP protocol
(list_tools / call_tool), against the real demo graph in memory."""

import asyncio
import json

from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.loader import load_topology
from kg_builder.mcp_server import create_server
from kg_builder.store import MemoryStore


def _server():
    cfg = Config(backend="memory", connectors=["demo"])
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return create_server(store)


def _call(server, name, args=None):
    result = asyncio.run(server.call_tool(name, args or {}))
    assert not result.is_error, result.content
    # List returns carry structured_content; dict returns come back as
    # one JSON text item (and list returns as one text item per element).
    if result.structured_content is not None:
        return result.structured_content["result"]
    items = [json.loads(c.text) for c in result.content]
    return items[0] if len(items) == 1 else items


def test_tools_are_listed():
    tools = asyncio.run(_server().list_tools())
    names = {t.name for t in tools}
    assert names == {"blast_radius", "bridge_path", "bgp_flaps", "spof",
                     "what_changed", "troubleshoot", "verify_failover",
                     "change_impact"}


def test_blast_radius_tool():
    out = _call(_server(), "blast_radius", {"node_id": "link:dx-ash-10g"})
    assert "svc:checkout" in out["services"]
    assert "app:payment-api" in out["things"]


def test_bridge_path_tool():
    out = _call(_server(), "bridge_path",
                {"dependency_id": "dep:checkout-payment"})
    elements = [row["element"] for row in out]
    assert "link:dx-ash-10g" in elements
    assert "device:fw-101" in elements


def test_bgp_flaps_tool():
    out = _call(_server(), "bgp_flaps")
    assert len(out) == 1
    assert out[0]["peer"] == "bgp:eqx-aws"


def test_troubleshoot_tool():
    out = _call(_server(), "troubleshoot", {"symptom": "checkout latency"})
    assert out["service"] == "svc:checkout"
    assert any("dx-ash-10g" in h for h in out["hypotheses"])
    assert "er-ash-10g" in out["recommended_action"]


def test_verify_failover_tool():
    out = _call(_server(), "verify_failover",
                {"failing_id": "link:dx-ash-10g",
                 "target_id": "link:er-ash-10g"})
    assert out["ok"]
    assert {c["name"] for c in out["checks"]} == {
        "target_exists", "target_healthy", "target_is_link",
        "target_independent"}


def test_change_impact_tool():
    out = _call(_server(), "change_impact",
                {"node_ids": ["link:dx-ash-10g"]})
    assert out["affected_services"] == ["svc:checkout"]
    assert out["verdict"] == "mitigated"
    assert out["affected_dependencies"][0]["failover_candidates"] == [
        "link:er-ash-10g"]
