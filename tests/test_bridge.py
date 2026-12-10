"""Bridge builder tests: joinable deps get a path, the rest don't."""

from kg_builder.bridge import build_bridge
from kg_builder.model import Topology


def _network():
    t = Topology()
    t.add_node("Router", "device:a", hostname="a", status="up")
    t.add_node("Router", "device:b", hostname="b", status="up")
    t.add_node("Link", "link:ab", status="up")
    t.add_rel("CONNECTS_TO", "device:a", "link:ab")
    t.add_rel("CONNECTS_TO", "link:ab", "device:b")
    return t


def test_bridge_joins_dependency_with_known_hosts():
    t = _network()
    t.add_node("APIService", "app:one", name="one")
    t.add_node("APIService", "app:two", name="two")
    t.add_node("ServiceEndpoint", "endpoint:one")
    t.add_node("ServiceEndpoint", "endpoint:two")
    t.add_rel("EXPOSES_ENDPOINT", "app:one", "endpoint:one")
    t.add_rel("EXPOSES_ENDPOINT", "app:two", "endpoint:two")
    t.add_rel("ENDPOINT_HOSTED_ON", "endpoint:one", "device:a")
    t.add_rel("ENDPOINT_HOSTED_ON", "endpoint:two", "device:b")
    t.add_rel("DEPENDS_ON", "app:one", "app:two")
    build_bridge(t)
    by_id = {n.id: n for n in t.nodes}
    assert by_id["dep:app-one-app-two"].label == "ServiceDependency"
    assert by_id["path:app-one-app-two"].label == "NetworkPath"
    consists = [r.end_id for r in t.rels
                if r.type == "CONSISTS_OF"
                and r.start_id == "path:app-one-app-two"]
    assert consists == ["device:a", "link:ab", "device:b"]


def test_bridge_skips_dependency_without_hosts():
    t = _network()
    t.add_node("APIService", "app:one", name="one")
    t.add_node("APIService", "app:two", name="two")
    t.add_rel("DEPENDS_ON", "app:one", "app:two")
    build_bridge(t)
    assert not any(n.label == "ServiceDependency" for n in t.nodes)
    # The plain dependsOn relationship stays: the dependency is known,
    # the path is not.
    assert any(r.type == "DEPENDS_ON" for r in t.rels)


def test_bridge_skips_dependency_already_covered():
    t = _network()
    t.add_node("APIService", "app:one", name="one")
    t.add_node("APIService", "app:two", name="two")
    t.add_node("ServiceEndpoint", "endpoint:one")
    t.add_node("ServiceEndpoint", "endpoint:two")
    t.add_rel("EXPOSES_ENDPOINT", "app:one", "endpoint:one")
    t.add_rel("EXPOSES_ENDPOINT", "app:two", "endpoint:two")
    t.add_rel("ENDPOINT_HOSTED_ON", "endpoint:one", "device:a")
    t.add_rel("ENDPOINT_HOSTED_ON", "endpoint:two", "device:b")
    t.add_rel("DEPENDS_ON", "app:one", "app:two")
    # A hand-built ServiceDependency already covers this pair.
    t.add_node("ServiceDependency", "dep:one-two")
    t.add_rel("FROM_SERVICE", "dep:one-two", "app:one")
    t.add_rel("TO_SERVICE", "dep:one-two", "app:two")
    build_bridge(t)
    by_id = {n.id: n for n in t.nodes}
    assert "dep:app-one-app-two" not in by_id
    assert "dep:one-two" in by_id
