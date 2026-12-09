"""Infrahub connector tests: fake GraphQL transport, real topology."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.infrahub import InfrahubConnector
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


def _device(name, status, role, interfaces):
    return {"node": {
        "name": {"value": name},
        "status": {"value": status},
        "role": {"value": role},
        "interfaces": {"edges": [
            {"node": iface} for iface in interfaces]}}}


def _iface(name, speed, addresses, description=None):
    node = {
        "name": {"value": name},
        "description": {"value": description} if description else None,
        "speed": {"value": speed},
        "ip_addresses": {"edges": [
            {"node": {"address": {"value": addr}}} for addr in addresses]},
    }
    return node


class FakeSession:
    def __init__(self):
        self.headers = {}

    def post(self, url, json=None, headers=None, timeout=30):
        assert headers and headers["Authorization"] == "Bearer fake-token"
        assert "InfraDevice" in json["query"]
        return FakeResponse({"data": {"InfraDevice": {"edges": [
            _device("edge1", "active", "router", [
                _iface("eth0", 10000, ["10.0.0.1/24"], "uplink"),
                _iface("eth1", 1000, []),
            ]),
            _device("sw1", "offline", "switch", [
                _iface("ge-0/0/0", 1000, ["10.0.1.1/24"]),
            ]),
        ]}}})


def _config():
    return Config(infrahub_url="http://localhost:8000",
                  infrahub_api_token="fake-token")


def test_infrahub_builds_topology():
    topo = InfrahubConnector(session=FakeSession()).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    assert by_id["device:edge1"].label == "Router"
    assert by_id["device:edge1"].props["status"] == "up"
    assert by_id["device:sw1"].label == "Switch"
    assert by_id["device:sw1"].props["status"] == "down"
    iface = by_id["interface:edge1:eth0"]
    assert iface.props["speedMbps"] == 10000
    assert iface.props["description"] == "uplink"
    assert by_id["ip:10.0.0.1/24"].props["ipAddressValue"] == "10.0.0.1/24"
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert ("device:edge1", "HAS_INTERFACE",
            "interface:edge1:eth0") in rels
    assert ("interface:edge1:eth0", "HAS_IP_ADDRESS",
            "ip:10.0.0.1/24") in rels
    for node in topo.nodes:
        assert node.props["discoverySource"] == "Infrahub API"
        assert node.props["confidence"] == 0.9


def test_infrahub_export_conforms_to_shacl():
    topo = InfrahubConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_infrahub_needs_credentials():
    import pytest

    with pytest.raises(ConnectorError, match="INFRAHUB_URL"):
        InfrahubConnector(session=FakeSession()).discover(Config())
