"""LibreNMS connector tests, against a fake REST API."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.librenms import LibreNMSConnector
from kg_builder.export import export_topology


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    """Fake LibreNMS REST API: path suffix -> payload."""

    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status

    def get(self, url, headers=None, params=None, timeout=None):
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)


def _payloads():
    return {
        "/api/v0/devices": {
            "status": "ok",
            "devices": [
                {"device_id": "1", "hostname": "edge-01", "status": "1",
                 "hardware": "Cisco ISR4331", "serial": "ABC123"},
                {"device_id": "2", "hostname": "core-01", "status": "0",
                 "hardware": "Cisco C9300", "serial": None},
            ],
        },
        "/api/v0/ports": {
            "status": "ok",
            "ports": [
                {"device_id": "1", "ifName": "Gi0/0/0",
                 "ifOperStatus": "up", "ifAdminStatus": "up",
                 "ifHighSpeed": "1000", "ifMtu": "1500",
                 "ifAlias": "Uplink to ISP",
                 "ifDescr": "GigabitEthernet0/0/0"},
                {"device_id": "1", "ifName": "Gi0/0/1",
                 "ifOperStatus": "down", "ifAdminStatus": "up",
                 "ifSpeed": "100000000", "ifMtu": "1500",
                 "ifDescr": "GigabitEthernet0/0/1"},
                {"device_id": "2", "ifName": "Gi0/0",
                 "ifOperStatus": "up", "ifHighSpeed": "10000",
                 "ifMtu": "9000", "ifDescr": "TenGigabitEthernet0/0"},
            ],
        },
        "/api/v0/bgp": {
            "status": "ok",
            "bgp_sessions": [
                {"device_id": "1", "bgpPeerIdentifier": "203.0.113.1",
                 "bgpPeerRemoteAs": "64512",
                 "bgpPeerState": "established"},
                {"device_id": "1", "bgpPeerIdentifier": "203.0.113.2",
                 "bgpPeerRemoteAs": "64513", "bgpPeerState": "idle"},
            ],
        },
        "/api/v0/alerts": {
            "status": "ok",
            "alerts": [
                {"id": "7", "device_id": "1", "rule_id": "3", "state": "1",
                 "timestamp": "2026-12-09 10:00:00"},
            ],
        },
    }


def _config():
    return Config(librenms_url="https://librenms.example",
                  librenms_token="token")


def test_librenms_maps_devices_ports_bgp_alerts():
    t = LibreNMSConnector(_FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert by_id["device:edge-01"].label == "NetworkDevice"
    assert by_id["device:edge-01"].props["status"] == "up"
    assert by_id["device:edge-01"].props["model"] == "Cisco ISR4331"
    assert by_id["device:edge-01"].props["serialNumber"] == "ABC123"
    assert by_id["device:core-01"].props["status"] == "down"
    assert by_id["interface:edge-01:Gi0/0/0"].label == "Interface"
    assert by_id["interface:edge-01:Gi0/0/0"].props["status"] == "up"
    assert by_id["interface:edge-01:Gi0/0/0"].props["speedMbps"] == 1000
    assert by_id["interface:edge-01:Gi0/0/0"].props["mtu"] == 1500
    assert (by_id["interface:edge-01:Gi0/0/0"].props["description"]
            == "Uplink to ISP")
    # ifHighSpeed absent: falls back to ifSpeed in bps / 1e6.
    assert by_id["interface:edge-01:Gi0/0/1"].props["speedMbps"] == 100
    assert by_id["interface:edge-01:Gi0/0/1"].props["status"] == "down"
    assert by_id["interface:core-01:Gi0/0"].props["speedMbps"] == 10000
    assert by_id["bgp:edge-01:203.0.113.1"].label == "BGPPeer"
    assert by_id["bgp:edge-01:203.0.113.1"].props["status"] == "up"
    assert by_id["bgp:edge-01:203.0.113.1"].props["asn"] == 64512
    assert by_id["bgp:edge-01:203.0.113.2"].props["status"] == "down"
    assert by_id["alert:librenms-7"].label == "Alert"
    assert by_id["alert:librenms-7"].props["lastSeen"].startswith(
        "2026-12-09T10:00:00")
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:edge-01",
            "interface:edge-01:Gi0/0/0") in rels
    assert ("HAS_BGP_SESSION", "device:edge-01",
            "bgp:edge-01:203.0.113.1") in rels
    assert ("MONITORS", "alert:librenms-7", "device:edge-01") in rels
    assert all(n.props.get("discoverySource") == "LibreNMS API"
               for n in t.nodes)


def test_librenms_export_conforms():
    t = LibreNMSConnector(_FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_librenms_missing_credentials():
    try:
        LibreNMSConnector().discover(Config())
    except ConnectorError as exc:
        assert "LIBRENMS_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_librenms_rejected_token():
    try:
        LibreNMSConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
