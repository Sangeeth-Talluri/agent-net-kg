"""SonicWall connector tests, against a fake SonicOS REST API.

Payloads use the vendor-documented shapes (KB examples for auth,
NAT and interface status; community-client endpoint map for
zones/rules/VPN) — they pin the tolerant parse and, above all,
the session discipline: no config mode, no preemption, always
log out.
"""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.sonicwall import SonicWallConnector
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
    """Records every call; GET payloads keyed by path suffix."""

    def __init__(self, payloads, login_status=200,
                 login_payload=None, fail_get=None):
        self._payloads = payloads
        self._login_status = login_status
        self._login_payload = login_payload
        self._fail_get = fail_get
        self.calls = []  # (method, url, json, auth)

    def post(self, url, json=None, auth=None, headers=None,
             timeout=None, verify=None):
        self.calls.append(("POST", url, json, auth))
        if url.endswith("/auth"):
            payload = self._login_payload
            if payload is None:
                payload = {"status": {"success": True}}
            return _FakeResponse(payload,
                                 status=self._login_status)
        return _FakeResponse({"status": {"success": True}})

    def delete(self, url, auth=None, headers=None, timeout=None,
               verify=None):
        self.calls.append(("DELETE", url, None, auth))
        return _FakeResponse({"status": {"success": True}})

    def get(self, url, auth=None, headers=None, timeout=None,
            verify=None):
        self.calls.append(("GET", url, None, auth))
        if self._fail_get and url.endswith(self._fail_get):
            raise RuntimeError("connection reset")
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload)
        return _FakeResponse({}, status=404)


def _payloads():
    return {
        "/version": {"firmware_version": "SonicOS 7.1.1-7040",
                     "model": "TZ 570", "hostname": "edge-fw"},
        "/reporting/interfaces/ipv4/status": [
            {"name": "X0", "zone": "LAN", "ip_mode": "Static",
             "ip_address": "192.168.1.1",
             "subnet_mask": "255.255.255.0",
             "status": "1 Gbps Full Duplex", "enabled": True,
             "comment": "Default LAN"},
            {"name": "X1", "zone": "WAN", "ip_mode": "DHCP",
             "ip_address": "203.0.113.2",
             "status": "1 Gbps Full Duplex", "enabled": True},
            {"name": "X2", "zone": "DMZ", "ip_address": "0.0.0.0",
             "status": "No Link", "enabled": True},
            {"name": "X3", "zone": "LAN", "ip_address": "10.0.0.1",
             "status": "1 Gbps Full Duplex", "enabled": False},
        ],
        "/zones": {"zones": [
            {"name": "LAN", "security_type": "trusted",
             "interface_trust": True},
            {"name": "WAN", "security_type": "untrusted"},
            {"name": "DMZ", "security_type": "public"},
        ]},
        "/security-policies/ipv4": {"security_policies": [
            {"ipv4": {"name": "LAN to WAN", "enable": True,
                      "action": "allow", "from": "LAN",
                      "to": "WAN",
                      "source": {"any": True},
                      "destination": {"any": True},
                      "service": {"any": True}}},
            {"ipv4": {"name": "Block WAN to LAN", "enable": False,
                      "action": "deny", "from": "WAN",
                      "to": "LAN"}},
        ]},
        "/nat-policies/ipv4": {"nat_policies": [
            {"ipv4": {"name": "Inbound NAT 3389", "enable": True,
                      "inbound": "X1", "outbound": "any",
                      "source": {"any": True},
                      "translated_source": {"original": True},
                      "destination": {"name": "Term Public"},
                      "translated_destination":
                          {"name": "Term Private"},
                      "service": {"name": "Terminal 3389"},
                      "translated_service": {"original": True}}},
        ]},
        "/vpn/policies/ipv4/site-to-site": {"vpn_policies": [
            {"ipv4": {"name": "branch-vpn", "enable": True,
                      "gateway": {"primary": "198.51.100.1"},
                      "local_network": {"name": "LAN Subnet"},
                      "remote_network": {"name": "Branch Subnet"}}},
            {"ipv4": {"name": "off-vpn", "enable": False,
                      "gateway": {"primary": "198.51.100.2"}}},
        ]},
    }


def _discover(session=None):
    cfg = Config(sonicwall_url="https://fw.example.com",
                 sonicwall_username="admin",
                 sonicwall_password="secret")
    return SonicWallConnector(
        session=session or _FakeSession(_payloads())).discover(cfg)


def _nodes(t, label):
    return {n.id: n for n in t.nodes if label in n.all_labels()}


def test_sonicwall_maps_firewall_interfaces_zones():
    session = _FakeSession(_payloads())
    t = _discover(session)
    fw = _nodes(t, "Firewall")["device:fw.example.com"]
    assert fw.props["hostname"] == "edge-fw"
    assert fw.props["firmwareVersion"] == "SonicOS 7.1.1-7040"
    assert fw.props["model"] == "TZ 570"
    assert fw.props["status"] == "up"

    ifaces = _nodes(t, "Interface")
    x0 = ifaces["interface:fw.example.com:X0"]
    assert x0.props["status"] == "up"
    assert x0.props["speedMbps"] == 1000
    # Reported no-link and disabled both read down, never up.
    assert ifaces["interface:fw.example.com:X2"].props[
        "status"] == "down"
    assert ifaces["interface:fw.example.com:X3"].props[
        "status"] == "down"
    ips = _nodes(t, "IPAddress")
    assert "ip:192.168.1.1" in ips and "ip:203.0.113.2" in ips
    assert "ip:0.0.0.0" not in ips
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("IN_ZONE", "interface:fw.example.com:X0",
            "zone:fw.example.com:LAN") in rels
    assert ("HAS_IP_ADDRESS", "interface:fw.example.com:X1",
            "ip:203.0.113.2") in rels


def test_sonicwall_session_discipline():
    session = _FakeSession(_payloads())
    _discover(session)
    methods = [(m, u) for m, u, _, _ in session.calls]
    # Login first, without override (never preempt), then
    # release config mode, reads, logout last.
    assert methods[0][0] == "POST"
    assert methods[0][1].endswith("/api/sonicos/auth")
    assert session.calls[0][2] == {"override": False}
    assert methods[1][0] == "POST"
    assert methods[1][1].endswith("/non-config-mode")
    assert methods[-1][0] == "DELETE"
    assert methods[-1][1].endswith("/api/sonicos/auth")
    # Config mode is never taken and pending config never
    # committed; the only POSTs are auth + non-config-mode.
    posts = [u for m, u in methods if m == "POST"]
    assert all(u.endswith(("/auth", "/non-config-mode"))
               for u in posts)
    assert not any(u.endswith("/config-mode") for _, u in methods)
    assert not any("config/pending" in u for _, u in methods)
    # Basic auth on every call.
    assert all(auth == ("admin", "secret")
               for _, _, _, auth in session.calls)


def test_sonicwall_logout_even_when_a_read_fails():
    session = _FakeSession(
        _payloads(), fail_get="/reporting/interfaces/ipv4/status")
    t = _discover(session)  # partial result, not a crash
    assert _nodes(t, "FirewallRule")
    assert session.calls[-1][0] == "DELETE"


def test_sonicwall_rules_nat_and_vpn_status_honesty():
    t = _discover()
    rules = _nodes(t, "FirewallRule")
    assert rules["rule:fw.example.com:LAN to WAN"].props[
        "action"] == "allow"
    assert "[disabled]" in rules[
        "rule:fw.example.com:Block WAN to LAN"].props[
        "description"]
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("DEPENDS_ON", "zone:fw.example.com:LAN",
            "zone:fw.example.com:WAN") in rels
    assert ("DEPENDS_ON", "zone:fw.example.com:WAN",
            "zone:fw.example.com:LAN") not in rels

    nat = _nodes(t, "NATRule")["nat:fw.example.com:Inbound NAT 3389"]
    assert nat.props["sourceTranslation"] == "original"
    assert nat.props["destinationTranslation"] == "Term Private"

    tunnels = _nodes(t, "VPNTunnel")
    # Configured, no live state published: degraded, never up.
    assert tunnels["link:fw.example.com:branch-vpn"].props[
        "status"] == "degraded"
    assert "198.51.100.1" in tunnels[
        "link:fw.example.com:branch-vpn"].props["description"]
    assert tunnels["link:fw.example.com:off-vpn"].props[
        "status"] == "down"


def test_sonicwall_gen6_access_rules_fallback():
    payloads = _payloads()
    rules = payloads.pop("/security-policies/ipv4")
    payloads["/access-rules/ipv4"] = {
        "access_rules": rules["security_policies"]}
    t = _discover(_FakeSession(payloads))
    assert "rule:fw.example.com:LAN to WAN" in _nodes(
        t, "FirewallRule")


def test_sonicwall_login_rejected_busy_and_missing_env():
    with pytest.raises(ConnectorError, match="rejected"):
        _discover(_FakeSession(_payloads(), login_status=403))
    busy = {"status": {"success": False}}
    with pytest.raises(ConnectorError, match="never preempts"):
        _discover(_FakeSession(_payloads(), login_payload=busy))
    with pytest.raises(ConnectorError, match="SONICWALL_URL"):
        SonicWallConnector(session=_FakeSession({})).discover(
            Config())


def test_sonicwall_all_collections_failing_raises():
    session = _FakeSession({})
    with pytest.raises(ConnectorError, match="disabled by default"):
        _discover(session)
    # Still logged out cleanly.
    assert session.calls[-1][0] == "DELETE"


def test_sonicwall_export_conforms():
    t = _discover()
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms
