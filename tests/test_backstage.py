"""Backstage connector tests: fake catalog API, real topology shape."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.backstage import BackstageConnector
from kg_builder.export import export_topology


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def _entity(kind, name, spec, title=None):
    return {
        "apiVersion": "backstage.io/v1alpha1",
        "kind": kind,
        "metadata": {"name": name, "title": title or name},
        "spec": spec,
    }


class FakeCatalog:
    def get(self, url, params=None, headers=None, timeout=30):
        assert url.endswith("/api/catalog/entities")
        kind = (params or {}).get("filter", "")
        if kind == "kind=System":
            return FakeResponse({"items": [
                _entity("System", "checkout-system",
                        {"owner": "team-checkout"}),
            ]})
        if kind == "kind=Component":
            return FakeResponse({"items": [
                _entity("Component", "checkout-api", {
                    "type": "service", "lifecycle": "production",
                    "owner": "team-checkout", "system": "checkout-system",
                    "providesApis": ["api:default/checkout-api"],
                    "dependsOn": ["component:default/payment-api"],
                }),
                _entity("Component", "payment-api", {
                    "type": "service", "lifecycle": "production",
                    "owner": "team-payments", "system": "checkout-system",
                    "providesApis": ["api:default/payment-api"],
                    "consumesApis": ["api:default/inventory-api"],
                }),
                _entity("Component", "inventory-api", {
                    "type": "service", "lifecycle": "production",
                    "owner": "team-inventory",
                    "providesApis": ["api:default/inventory-api"],
                }),
            ]})
        if kind == "kind=API":
            return FakeResponse({"items": [
                _entity("API", "checkout-api",
                        {"type": "openapi", "system": "checkout-system"}),
                _entity("API", "payment-api",
                        {"type": "openapi", "system": "checkout-system"}),
                _entity("API", "inventory-api",
                        {"type": "openapi", "system": "checkout-system"}),
            ]})
        if kind == "kind=Resource":
            return FakeResponse({"items": [
                _entity("Resource", "inventory-db", {
                    "type": "database", "owner": "team-inventory",
                }),
            ]})
        raise AssertionError(f"unexpected filter: {kind}")


def _config():
    return Config(backstage_url="https://backstage.example.com",
                  backstage_token="fake-token")


def _topo():
    return BackstageConnector(FakeCatalog()).discover(_config())


def test_backstage_maps_system_component_api_resource():
    t = _topo()
    by_id = {n.id: n for n in t.nodes}
    assert by_id["svc:checkout-system"].label == "BusinessService"
    assert by_id["app:checkout-api"].label == "APIService"
    assert by_id["app:payment-api"].label == "APIService"
    assert by_id["endpoint:checkout-api"].label == "ServiceEndpoint"
    assert by_id["app:inventory-db"].label == "Database"
    # No ServiceDependency nodes: the service graph is dependsOn rels.
    assert not any(n.label == "ServiceDependency" for n in t.nodes)


def test_backstage_depends_on_from_catalog_and_apis():
    t = _topo()
    deps = {(r.start_id, r.end_id) for r in t.rels
            if r.type == "DEPENDS_ON"}
    # checkout-api dependsOn payment-api (catalog dependsOn).
    assert ("app:checkout-api", "app:payment-api") in deps
    # payment-api consumes inventory-api -> depends on inventory-api.
    assert ("app:payment-api", "app:inventory-api") in deps
    # The system depends on its components.
    assert ("svc:checkout-system", "app:checkout-api") in deps
    assert ("svc:checkout-system", "app:payment-api") in deps
    # The service exposes its API as an endpoint.
    exposes = {(r.start_id, r.end_id) for r in t.rels
               if r.type == "EXPOSES_ENDPOINT"}
    assert ("app:checkout-api", "endpoint:checkout-api") in exposes


def test_backstage_export_conforms():
    g = export_topology(_topo())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_backstage_missing_url():
    import pytest

    from kg_builder.connectors.base import ConnectorError
    with pytest.raises(ConnectorError, match="BACKSTAGE_URL"):
        BackstageConnector(FakeCatalog()).discover(Config())
