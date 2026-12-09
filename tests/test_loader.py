"""Loader tests: MERGE-based, idempotent, multi-label nodes, and
relationships with unknown endpoints are skipped, not crashed on.
"""

from kg_builder.config import Config
from kg_builder.connectors.demo import DemoConnector
from kg_builder.loader import load_topology
from kg_builder.model import Topology
from tests.conftest import FakeStore


def test_loader_writes_every_node_once():
    topo = DemoConnector().discover(Config())
    store = FakeStore()
    counts = load_topology(store, topo)
    node_merges = [c for c, _ in store.executed if c.startswith("MERGE (n:")]
    assert len(node_merges) == len(topo.nodes)
    assert counts["nodes"] == len(topo.nodes)
    assert counts["skipped_relationships"] == 0


def test_loader_merges_all_labels():
    topo = DemoConnector().discover(Config())
    store = FakeStore()
    load_topology(store, topo)
    branch = next(
        (c, p) for c, p in store.executed
        if p.get("id") == "site:branch-101"
    )
    assert "BranchOffice:Site" in branch[0]


def test_loader_writes_every_relationship():
    topo = DemoConnector().discover(Config())
    store = FakeStore()
    counts = load_topology(store, topo)
    rel_merges = [c for c, _ in store.executed if "-[r:" in c]
    assert len(rel_merges) == len(topo.rels)
    assert counts["relationships"] == len(topo.rels)


def test_loader_skips_unknown_endpoints():
    topo = Topology()
    topo.add_node("Device", "device:a")
    topo.add_rel("DEPENDS_ON", "device:a", "device:missing")
    store = FakeStore()
    counts = load_topology(store, topo)
    assert counts["relationships"] == 0
    assert counts["skipped_relationships"] == 1
