"""Runtime service-graph tests: the shape B described — a service node
with its runtime platform, its telemetry, and its upstream / downstream
/ database dependencies."""

from pathlib import Path

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.custom_kg import CustomKGConnector
from kg_builder.discovery import run_discovery
from kg_builder.export import export_topology

FIXTURES = Path(__file__).parent / "fixtures"


def _config():
    return Config(
        connectors=["custom-kg", "file"],
        service_graph_file=str(FIXTURES / "runtime-service-graph.json"),
        service_mapping_file=str(FIXTURES / "runtime-service-mapping.yaml"),
        topology_file=str(FIXTURES / "runtime-network.json"),
    )


def test_runtime_kg_maps_platforms_and_telemetry():
    t = CustomKGConnector().discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert by_id["svc:checkout"].label == "BusinessService"
    assert by_id["app:payment"].label == "APIService"
    assert by_id["app:storefront"].label == "WebApplication"
    assert by_id["db:inventory-db"].label == "Database"
    assert by_id["platform:gke-prod"].label == "RuntimePlatform"
    assert by_id["platform:gke-prod"].props["platformType"] == "gke"
    assert by_id["platform:pcf-prod"].props["platformType"] == "pcf"
    assert by_id["platform:onprem-dc"].props["platformType"] == "onprem"
    assert by_id["metric:checkout-latency"].label == "Metric"
    assert by_id["log:checkout-errors"].label == "Log"
    assert by_id["trace:checkout-trace"].label == "Trace"
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    # Upstream (the storefront calls checkout), downstream, database.
    assert ("DEPENDS_ON", "app:storefront", "svc:checkout") in rels
    assert ("DEPENDS_ON", "svc:checkout", "app:payment") in rels
    assert ("DEPENDS_ON", "app:payment", "db:inventory-db") in rels
    # Where each service runs.
    assert ("RUNS_ON", "svc:checkout", "platform:gke-prod") in rels
    assert ("RUNS_ON", "app:payment", "platform:pcf-prod") in rels
    assert ("RUNS_ON", "db:inventory-db", "platform:onprem-dc") in rels
    # The service's telemetry.
    assert ("HAS_TELEMETRY", "svc:checkout",
            "metric:checkout-latency") in rels
    assert ("HAS_TELEMETRY", "svc:checkout", "log:checkout-errors") in rels
    assert ("HAS_TELEMETRY", "svc:checkout", "trace:checkout-trace") in rels


def test_runtime_kg_bridges_where_hosts_are_known():
    t = run_discovery(_config())
    by_id = {n.id: n for n in t.nodes}
    # checkout -> payment: both have a device host (their endpoints),
    # so the bridge joins them.
    assert "dep:svc-checkout-app-payment" in by_id
    consists = [r.end_id for r in t.rels
                if r.type == "CONSISTS_OF"
                and r.start_id == "path:svc-checkout-app-payment"]
    assert consists == ["device:ingress-01", "link:ingress-api",
                        "device:api-01"]
    # payment -> inventory-db: the database runs on a platform, not a
    # device, so there is no device host to path from. The dependency
    # stays a plain dependsOn — known, but with no invented path.
    assert "dep:app-payment-db-inventory-db" not in by_id
    assert any(r.type == "DEPENDS_ON"
               and r.start_id == "app:payment"
               and r.end_id == "db:inventory-db" for r in t.rels)


def test_runtime_kg_merged_export_conforms():
    g = export_topology(run_discovery(_config()))
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms
