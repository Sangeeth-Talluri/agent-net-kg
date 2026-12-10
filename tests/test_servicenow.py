"""ServiceNow CMDB service-graph tests: fake Table API, real shape."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.servicenow import ServiceNowConnector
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


class FakeTableAPI:
    def get(self, url, params=None, auth=None, timeout=30):
        if url.endswith("/api/now/table/cmdb_ci"):
            return FakeResponse({"result": [
                {"sys_id": "svc1", "name": "Checkout Service",
                 "sys_class_name": "cmdb_ci_service",
                 "operational_status": "1", "ip_address": ""},
                {"sys_id": "app1", "name": "Checkout API",
                 "sys_class_name": "cmdb_ci_appl",
                 "operational_status": "1", "ip_address": ""},
                {"sys_id": "app2", "name": "Payment API",
                 "sys_class_name": "cmdb_ci_appl",
                 "operational_status": "1", "ip_address": ""},
                {"sys_id": "srv1", "name": "web-01",
                 "sys_class_name": "cmdb_ci_server",
                 "operational_status": "1", "ip_address": "10.0.0.5"},
                {"sys_id": "rtr1", "name": "core-01",
                 "sys_class_name": "cmdb_ci_router",
                 "operational_status": "1", "ip_address": "10.0.0.1"},
            ]})
        if url.endswith("/api/now/table/cmdb_rel_type"):
            return FakeResponse({"result": [
                {"sys_id": "t1", "name": "Depends on::Used by"},
                {"sys_id": "t2", "name": "Runs on::Runs"},
            ]})
        if url.endswith("/api/now/table/cmdb_rel_ci"):
            return FakeResponse({"result": [
                # Checkout Service depends on Checkout API.
                {"parent": "app1", "child": "svc1", "type": "t1"},
                # Checkout API depends on Payment API.
                {"parent": "app2", "child": "app1", "type": "t1"},
                # Checkout API runs on web-01.
                {"parent": "srv1", "child": "app1", "type": "t2"},
            ]})
        raise AssertionError(f"unexpected URL: {url}")


def _config():
    return Config(servicenow_instance="https://acme.service-now.com",
                  servicenow_username="user",
                  servicenow_password="pass")


def _topo():
    return ServiceNowConnector(FakeTableAPI()).discover(_config())


def test_servicenow_maps_service_app_and_device():
    t = _topo()
    by_id = {n.id: n for n in t.nodes}
    assert by_id["svc:snow-svc1"].label == "BusinessService"
    assert by_id["app:snow-app1"].label == "BusinessApplication"
    assert by_id["device:snow-srv1"].label == "Server"
    assert by_id["device:snow-rtr1"].label == "Router"
    # The management IP becomes a proper Interface + IPAddress.
    assert "interface:snow-srv1:mgmt" in by_id
    assert by_id["ip:10.0.0.5"].label == "IPAddress"
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:snow-srv1",
            "interface:snow-srv1:mgmt") in rels
    assert ("HAS_IP_ADDRESS", "interface:snow-srv1:mgmt",
            "ip:10.0.0.5") in rels


def test_servicenow_relationships_become_depends_on_and_runs_on():
    t = _topo()
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    # "Depends on": the child depends on the parent.
    assert ("DEPENDS_ON", "svc:snow-svc1", "app:snow-app1") in rels
    assert ("DEPENDS_ON", "app:snow-app1", "app:snow-app2") in rels
    # "Runs on": the app runs on the server.
    assert ("RUNS_ON", "app:snow-app1", "device:snow-srv1") in rels


def test_servicenow_export_conforms():
    g = export_topology(_topo())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_servicenow_rejected_credentials():
    import pytest

    class Rejecting:
        def get(self, *a, **k):
            return FakeResponse({}, status=401)

    with pytest.raises(ConnectorError, match="rejected"):
        ServiceNowConnector(Rejecting()).discover(_config())
