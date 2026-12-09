"""End-to-end: load the demo topology into the memory backend and
troubleshoot it for real — no canned rows, no database."""

import pytest

from agent.troubleshoot import troubleshoot
from kg_builder import queries as q
from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore


def _loaded_store():
    cfg = Config(backend="memory", connectors=["demo"])
    store = MemoryStore(cfg)
    counts = load_topology(store, run_discovery(cfg))
    return store, counts


def test_demo_loads_into_memory():
    store, counts = _loaded_store()
    assert counts["nodes"] == 63
    assert counts["relationships"] == 73
    assert counts["skipped_relationships"] == 0
    # Idempotent: loading twice changes nothing.
    load_topology(store, run_discovery(Config(backend="memory",
                                              connectors=["demo"])))
    assert len(store.nodes) == 63
    assert len(store.rels) == 73


def test_agent_finds_real_root_cause():
    store, _ = _loaded_store()
    report = troubleshoot(store, "checkout latency")
    assert report["service"] == "svc:checkout"
    assert any("dx-ash-10g" in h and "degraded" in h
               for h in report["hypotheses"])
    assert any("flapping" in h for h in report["hypotheses"])
    assert any("dx-maint" in h for h in report["hypotheses"])
    assert "er-ash-10g" in report["recommended_action"]


def test_blast_radius_and_bridge_on_real_data():
    store, _ = _loaded_store()
    radius = q.blast_radius(store, "link:dx-ash-10g")
    assert "svc:checkout" in radius["services"]
    assert "app:payment-api" in radius["things"]
    path = q.bridge_path(store, "dep:checkout-payment")
    elements = [row["element"] for row in path]
    assert "link:dx-ash-10g" in elements
    assert "device:fw-101" in elements


def test_unknown_query_raises():
    store, _ = _loaded_store()
    with pytest.raises(RuntimeError, match="memory backend"):
        store.run("MATCH (n) RETURN n")
