"""Custom-KG adapter tests: fixture graph + mapping, real bridge."""

from pathlib import Path

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.custom_kg import CustomKGConnector
from kg_builder.discovery import run_discovery
from kg_builder.export import export_topology

FIXTURES = Path(__file__).parent / "fixtures"


def _config():
    return Config(
        connectors=["custom-kg", "file"],
        service_graph_file=str(FIXTURES / "custom-service-graph.json"),
        service_mapping_file=str(FIXTURES / "custom-service-mapping.yaml"),
        topology_file=str(FIXTURES / "custom-network.json"),
    )


def test_custom_kg_maps_services_and_dependencies():
    t = CustomKGConnector().discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert by_id["svc:checkout"].label == "BusinessService"
    assert by_id["app:payment"].label == "APIService"
    assert by_id["db:inventory-db"].label == "Database"
    assert by_id["endpoint:checkout-api"].label == "ServiceEndpoint"
    deps = {(r.start_id, r.end_id) for r in t.rels
            if r.type == "DEPENDS_ON"}
    assert ("svc:checkout", "app:payment") in deps
    # CALLS is mapped as a dependency too.
    assert ("app:payment", "db:inventory-db") in deps
    hosts = {(r.start_id, r.end_id) for r in t.rels
             if r.type == "ENDPOINT_HOSTED_ON"}
    assert ("endpoint:checkout-api", "device:web-01") in hosts
    runs = {(r.start_id, r.end_id) for r in t.rels
            if r.type == "RUNS_ON"}
    assert ("db:inventory-db", "device:db-01") in runs


def test_custom_kg_plus_network_bridges_end_to_end():
    """Service graph + network graph -> the bridge joins them."""
    t = run_discovery(_config())
    by_id = {n.id: n for n in t.nodes}
    dep = by_id.get("dep:svc-checkout-app-payment")
    assert dep is not None and dep.label == "ServiceDependency"
    path = by_id.get("path:svc-checkout-app-payment")
    assert path is not None and path.label == "NetworkPath"
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_NETWORK_PATH", "dep:svc-checkout-app-payment",
            "path:svc-checkout-app-payment") in rels
    consists = [r.end_id for r in t.rels
                if r.type == "CONSISTS_OF"
                and r.start_id == "path:svc-checkout-app-payment"]
    assert consists == ["device:web-01", "link:web-api", "device:api-01"]
    # The payment -> inventory-db dependency joins too.
    assert "dep:app-payment-db-inventory-db" in by_id


def test_custom_kg_merged_export_conforms():
    g = export_topology(run_discovery(_config()))
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_custom_kg_missing_files():
    import pytest
    with pytest.raises(ConnectorError, match="not found"):
        CustomKGConnector().discover(Config(
            service_graph_file="/no/such/graph.json",
            service_mapping_file=str(
                FIXTURES / "custom-service-mapping.yaml")))
    with pytest.raises(ConnectorError, match="not found"):
        CustomKGConnector().discover(Config(
            service_graph_file=str(
                FIXTURES / "custom-service-graph.json"),
            service_mapping_file="/no/such/mapping.yaml"))


def test_custom_kg_missing_config():
    import pytest
    with pytest.raises(ConnectorError, match="KG_SERVICE_GRAPH"):
        CustomKGConnector().discover(Config())
