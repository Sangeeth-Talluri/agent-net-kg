"""Change impact: what breaks if we change this node?"""

from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.impact import change_impact
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore


def _store(*connectors: str) -> MemoryStore:
    cfg = Config(backend="memory", connectors=list(connectors))
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def test_change_impact_demo_is_mitigated_by_failover():
    result = change_impact(_store("demo"), ["link:dx-ash-10g"])
    assert result["affected_services"] == ["svc:checkout"]
    assert result["affected_things"] == [
        "app:checkout-api", "app:payment-api", "cloud:vpc-prod",
        "svc:checkout"]
    assert len(result["affected_dependencies"]) == 1
    dep = result["affected_dependencies"][0]
    assert dep["dependency"] == "dep:checkout-payment"
    assert dep["from_service"] == "app:checkout-api"
    assert dep["to_service"] == "app:payment-api"
    assert dep["changed_on_path"] == ["link:dx-ash-10g"]
    assert dep["failover_candidates"] == ["link:er-ash-10g"]
    assert result["verdict"] == "mitigated"


def test_change_impact_both_interconnects_is_blocking():
    # Take down the degraded link AND its failover target: no way
    # around left, so the change blocks.
    result = change_impact(_store("demo"),
                           ["link:dx-ash-10g", "link:er-ash-10g"])
    assert result["affected_services"] == ["svc:checkout"]
    dep = result["affected_dependencies"][0]
    assert dep["failover_candidates"] == []
    assert result["verdict"] == "blocking"


def test_change_impact_campus_has_no_modeled_path():
    # The campus service is affected, but its dependency has no
    # network path in the graph (no device host), so there is nothing
    # to check a failover against. The impact is real; the route is
    # not modeled — and the verdict says so instead of guessing.
    result = change_impact(_store("campus"), ["link:campus-circuit"])
    assert result["affected_services"] == ["svc:CampusWifi"]
    assert result["affected_dependencies"] == []
    assert result["verdict"] == "service impact, no modeled path"


def test_change_impact_datacenter_is_blocking():
    # The datacenter has no healthy cloud interconnect to fail over
    # to, so taking down the degraded MPLS link breaks the only
    # modeled path for the order -> inventory dependency.
    result = change_impact(_store("datacenter"), ["link:mpls-dc"])
    assert result["affected_services"] == ["svc:OrderService"]
    dep = result["affected_dependencies"][0]
    assert dep["dependency"] == "dep:dep-order-inventory"
    assert dep["failover_candidates"] == []
    assert result["verdict"] == "blocking"


def test_change_impact_unused_link_has_no_service_impact():
    result = change_impact(_store("demo"), ["link:circuit-101-ispB"])
    assert result["affected_services"] == []
    assert result["affected_dependencies"] == []
    assert result["verdict"] == "no service impact"
