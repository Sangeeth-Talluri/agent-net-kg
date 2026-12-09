"""Demo topology tests: the built-in fictional enterprise must mirror
the ontology and the sample data, and merging must deduplicate.
"""

from kg_builder.config import Config
from kg_builder.connectors.demo import DemoConnector


def _topology():
    return DemoConnector().discover(Config())


def _has_rel(topo, type_, start, end):
    return any(
        r.type == type_ and r.start_id == start and r.end_id == end
        for r in topo.rels
    )


def test_demo_topology_has_substance():
    topo = _topology()
    assert len(topo.nodes) >= 60
    assert len(topo.rels) >= 60


def test_demo_dependency_chain():
    topo = _topology()
    assert _has_rel(topo, "DEPENDS_ON", "app:checkout-api", "app:payment-api")
    assert _has_rel(topo, "DEPENDS_ON", "app:payment-api", "cloud:vpc-prod")
    assert _has_rel(topo, "DEPENDS_ON", "cloud:vpc-prod", "link:dx-ash-10g")


def test_demo_bridge_path():
    topo = _topology()
    assert _has_rel(
        topo, "HAS_NETWORK_PATH", "dep:checkout-payment", "path:checkout-payment"
    )
    assert _has_rel(
        topo, "CONSISTS_OF", "path:checkout-payment", "link:dx-ash-10g"
    )
    assert _has_rel(
        topo, "CONSISTS_OF", "path:checkout-payment", "device:fw-101"
    )
    assert _has_rel(
        topo, "FROM_SERVICE", "dep:checkout-payment", "app:checkout-api"
    )
    assert _has_rel(
        topo, "TO_SERVICE", "dep:checkout-payment", "app:payment-api"
    )


def test_demo_branch_has_dual_isp():
    topo = _topology()
    circuits = [
        r for r in topo.rels
        if r.type == "USES_CIRCUIT" and r.start_id == "site:branch-101"
    ]
    assert len(circuits) == 2


def test_demo_incident_and_session():
    topo = _topology()
    assert _has_rel(
        topo, "CAUSED_BY", "incident:2026-1209-01", "change:dx-maint"
    )
    assert _has_rel(topo, "HAS_HYPOTHESIS", "session:01", "hyp:bgp-flap")
    assert _has_rel(
        topo, "IDENTIFIES_ROOT_CAUSE", "hyp:bgp-flap", "root:dx-bgp"
    )
    assert _has_rel(
        topo, "RESOLVED_BY", "incident:2026-1209-01", "rem:failover-er"
    )


def test_demo_degraded_link():
    topo = _topology()
    dx = next(n for n in topo.nodes if n.id == "link:dx-ash-10g")
    assert dx.props["status"] == "degraded"


def test_merge_deduplicates():
    topo = _topology()
    nodes, rels = len(topo.nodes), len(topo.rels)
    topo.merge(_topology())
    assert len(topo.nodes) == nodes
    assert len(topo.rels) == rels
