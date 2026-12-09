"""Suzieq connector tests: fake REST transport, real topology shape."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.suzieq import SuzieqConnector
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


class FakeSession:
    def __init__(self):
        self.headers = {}

    def get(self, url, params=None, timeout=30):
        assert params and params.get("access_token") == "fake-key"
        if "/api/v2/device/show" in url:
            return FakeResponse([
                {"hostname": "spine01", "vendor": "Arista",
                 "model": "DCS-7050", "status": "alive",
                 "timestamp": 1796000000000},
                {"hostname": "leaf01", "vendor": "Arista",
                 "model": "DCS-7050", "status": "dead",
                 "timestamp": 1796000000000},
            ])
        if "/api/v2/interfaces/show" in url:
            return FakeResponse({"data": [
                {"hostname": "spine01", "ifname": "Ethernet1",
                 "state": "up", "mtu": 9000, "speed": 10000,
                 "description": "to leaf01",
                 "timestamp": 1796000000000},
                {"hostname": "spine01", "ifname": "Ethernet2",
                 "state": "down", "mtu": 1500, "speed": 1000,
                 "timestamp": 1796000000000},
            ]})
        if "/api/v2/bgp/show" in url:
            return FakeResponse([
                {"hostname": "spine01", "peer": "10.0.0.2",
                 "peerHostname": "leaf01", "asn": 65001,
                 "state": "Established", "timestamp": 1796000000000},
                {"hostname": "leaf01", "peer": "10.0.0.1",
                 "peerHostname": "spine01", "asn": 65001,
                 "state": "NotEstd", "timestamp": 1796000000000},
            ])
        raise AssertionError(f"unexpected URL: {url}")


def _config():
    return Config(suzieq_url="https://suzieq.example.com:8000",
                  suzieq_api_key="fake-key")


def test_suzieq_builds_topology():
    topo = SuzieqConnector(session=FakeSession()).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    assert by_id["device:spine01"].props["status"] == "up"
    assert by_id["device:leaf01"].props["status"] == "down"
    assert by_id["device:spine01"].props["vendorName"] == "Arista"
    iface = by_id["interface:spine01:Ethernet1"]
    assert iface.props["status"] == "up"
    assert iface.props["mtu"] == 9000
    assert iface.props["speedMbps"] == 10000
    assert by_id["interface:spine01:Ethernet2"].props["status"] == "down"
    assert by_id["bgp:spine01:10.0.0.2"].props["status"] == "up"
    assert by_id["bgp:leaf01:10.0.0.1"].props["status"] == "down"
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert ("device:spine01", "HAS_INTERFACE",
            "interface:spine01:Ethernet1") in rels
    assert ("device:spine01", "HAS_BGP_SESSION",
            "bgp:spine01:10.0.0.2") in rels
    for node in topo.nodes:
        assert node.props["discoverySource"] == "Suzieq API"
        assert node.props["confidence"] == 0.95
        assert node.props["lastSeen"]


def test_suzieq_export_conforms_to_shacl():
    topo = SuzieqConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_suzieq_needs_credentials():
    import pytest

    with pytest.raises(ConnectorError, match="SUZIEQ_URL"):
        SuzieqConnector(session=FakeSession()).discover(Config())
