"""Fortinet FortiGate connector tests, against a fake FortiOS API."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.fortigate import FortiGateConnector
from kg_builder.export import export_topology


class _FakeResponse:
    def __init__(self, payload=None, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    """Fake FortiOS API: path suffix -> JSON payload."""

    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status

    def get(self, url, headers=None, params=None, timeout=None):
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)


def _ok(results):
    return {"http_method": "GET", "results": results,
            "vdom": "root", "status": "success"}


def _payloads():
    return {
        # Single-object monitor response: results is a dict, not a list.
        "/monitor/system/status": _ok({
            "hostname": "fgt-60f-01", "model": "FortiGate-60F",
            "version": "v7.4.0", "serial": "FG60FTK00000001",
            "uptime": 86400}),
        "/monitor/system/interface": _ok([
            {"name": "port1", "alias": "WAN", "ip": "203.0.113.1 255.255.255.0",
             "mac": "00:11:22:33:44:55", "link": True, "speed": 1000,
             "status": "up"},
            {"name": "port2", "alias": "LAN", "ip": "10.0.0.1 255.255.255.0",
             "mac": "00:11:22:33:44:56", "link": True, "speed": 1000,
             "status": "up"},
            {"name": "port3", "alias": "DMZ", "ip": "0.0.0.0 0.0.0.0",
             "mac": "00:11:22:33:44:57", "link": False, "speed": 0,
             "status": "down"},
        ]),
        "/cmdb/system/zone": _ok([
            {"name": "wan-zone", "interface": [{"name": "port1"}]},
            {"name": "lan-zone",
             "interface": [{"name": "port2"}, {"name": "port3"}]},
        ]),
        "/cmdb/firewall/policy": _ok([
            {"policyid": 1, "name": "lan-to-wan",
             "srcintf": [{"name": "port2"}],
             "dstintf": [{"name": "port1"}],
             "srcaddr": [{"name": "all"}], "dstaddr": [{"name": "all"}],
             "service": [{"name": "ALL"}], "action": "accept",
             "status": "enable", "schedule": "always",
             "comments": "LAN out to the internet"},
            {"policyid": 2, "name": "deny-dmz",
             "srcintf": [{"name": "port3"}],
             "dstintf": [{"name": "port1"}],
             "srcaddr": [{"name": "all"}], "dstaddr": [{"name": "all"}],
             "service": [{"name": "ALL"}], "action": "deny",
             "status": "disable", "schedule": "always"},
        ]),
        "/monitor/firewall/policy": _ok([
            {"policyid": 1, "hits": 1234, "bytes": 567890},
            {"policyid": 2, "hits": 0, "bytes": 0},
        ]),
        "/cmdb/vpn.ipsec/phase1-interface": _ok([
            {"name": "tunnel-dc", "remote-gw": "198.51.100.1",
             "interface": "port1"},
        ]),
        "/monitor/vpn/ipsec": _ok([
            {"name": "tunnel-dc", "status": "up"},
        ]),
    }


def _config():
    return Config(fortigate_url="https://fgt-60f-01.example",
                  fortigate_api_key="key", fortigate_vdom="root")


def test_fortigate_maps_firewall_interfaces_zones_rules_tunnel():
    t = FortiGateConnector(
        _FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    fw = by_id["device:fgt-60f-01"]
    assert fw.label == "Firewall"
    assert "NetworkDevice" in fw.labels
    assert fw.props["hostname"] == "fgt-60f-01"
    assert fw.props["model"] == "FortiGate-60F"
    assert fw.props["serialNumber"] == "FG60FTK00000001"
    assert fw.props["firmwareVersion"] == "v7.4.0"
    assert fw.props["status"] == "up"

    assert by_id["interface:fgt-60f-01:port1"].props["status"] == "up"
    assert by_id["interface:fgt-60f-01:port1"].props[
        "description"] == "WAN"
    assert by_id["interface:fgt-60f-01:port1"].props[
        "speedMbps"] == 1000
    assert by_id["interface:fgt-60f-01:port3"].props["status"] == "down"
    assert by_id["ip:203.0.113.1"].label == "IPAddress"
    assert by_id["ip:203.0.113.1"].props[
        "ipAddressValue"] == "203.0.113.1"
    # 0.0.0.0 (unaddressed interface) gets no IP node.
    assert "ip:0.0.0.0" not in by_id

    assert by_id["zone:fgt-60f-01:wan-zone"].label == "SecurityZone"
    assert by_id["zone:fgt-60f-01:lan-zone"].label == "SecurityZone"

    assert by_id["policy:fgt-60f-01:root"].label == "FirewallPolicy"
    allow = by_id["rule:fgt-60f-01:1"]
    assert allow.props["action"] == "accept"
    assert allow.props["name"] == "lan-to-wan"
    assert "port2 -> port1" in allow.props["description"]
    assert "service: ALL" in allow.props["description"]
    assert "hits: 1234" in allow.props["description"]
    assert "bytes: 567890" in allow.props["description"]
    assert "LAN out to the internet" in allow.props["description"]
    deny = by_id["rule:fgt-60f-01:2"]
    assert deny.props["action"] == "deny"
    assert "[disabled]" in deny.props["description"]

    tunnel = by_id["link:fgt-60f-01:tunnel-dc"]
    assert tunnel.label == "VPNTunnel"
    assert "Link" in tunnel.labels
    assert tunnel.props["status"] == "up"
    assert "198.51.100.1" in tunnel.props["description"]

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:fgt-60f-01",
            "interface:fgt-60f-01:port1") in rels
    assert ("HAS_IP_ADDRESS", "interface:fgt-60f-01:port1",
            "ip:203.0.113.1") in rels
    assert ("IN_ZONE", "interface:fgt-60f-01:port1",
            "zone:fgt-60f-01:wan-zone") in rels
    assert ("IN_ZONE", "interface:fgt-60f-01:port3",
            "zone:fgt-60f-01:lan-zone") in rels
    assert ("APPLIES_TO", "policy:fgt-60f-01:root",
            "device:fgt-60f-01") in rels
    assert ("ENFORCED_BY", "rule:fgt-60f-01:1",
            "policy:fgt-60f-01:root") in rels
    assert ("TERMINATES_AT", "link:fgt-60f-01:tunnel-dc",
            "device:fgt-60f-01") in rels
    assert all(n.props.get("discoverySource") == "FortiOS API"
               for n in t.nodes)


def test_fortigate_export_conforms():
    t = FortiGateConnector(
        _FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_fortigate_missing_credentials():
    try:
        FortiGateConnector().discover(Config())
    except ConnectorError as exc:
        assert "FORTIGATE_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_fortigate_rejected_key():
    try:
        FortiGateConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
