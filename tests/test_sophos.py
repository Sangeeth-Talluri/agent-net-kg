"""Sophos SFOS 23 connector tests, against a fake local REST API.

Payloads use the plausible camelCase shapes documented in the
connector docstring — the full endpoint catalogue is not publicly
indexed, so these pin the tolerant parse, not a live capture.
"""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.sophos import SophosConnector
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
    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status
        self.calls = []

    def get(self, url, headers=None, timeout=None, verify=None):
        self.calls.append((url, headers))
        if self._status != 200:
            return _FakeResponse({}, status=self._status)
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload)
        return _FakeResponse({}, status=404)


def _payloads():
    return {
        "/networking/zones": {"items": [
            {"name": "LAN", "type": "LAN"},
            {"name": "WAN", "type": "WAN"},
        ]},
        "/networking/interfaces": [
            {"name": "Port1", "zone": "LAN", "mtu": 1500,
             "ipv4": {"address": "192.168.1.1"},
             "linkStatus": "connected"},
            {"name": "Port2", "networkZone": "WAN",
             "ipAddress": "203.0.113.2"},
            {"name": "Port3", "zone": "LAN", "enabled": False},
        ],
        "/rules/firewall-rules": {"items": [
            {"name": "LAN to WAN", "action": "accept",
             "enabled": True, "sourceZones": ["LAN"],
             "destinationZones": ["WAN"],
             "sourceNetworks": ["LAN network"],
             "services": ["HTTP", "HTTPS"]},
            {"name": "Block WAN", "action": "drop",
             "enabled": False, "sourceZones": ["WAN"],
             "destinationZones": ["LAN"]},
        ]},
        "/nat/nat-rules": [
            {"name": "Masquerade", "enabled": True,
             "originalSource": ["LAN network"],
             "translatedSource": "MASQ",
             "translatedDestination": "Original"},
        ],
        "/vpn/ipsec-connections": {"items": [
            {"name": "branch-vpn", "enabled": True,
             "remoteGateway": "198.51.100.1",
             "localSubnets": ["192.168.1.0/24"],
             "remoteSubnets": ["10.10.0.0/24"],
             "connectionStatus": "active"},
            {"name": "idle-vpn", "enabled": True},
            {"name": "off-vpn", "enabled": False,
             "connectionStatus": "active"},
        ]},
    }


def _discover(session=None):
    cfg = Config(sophos_url="https://fw.example.com:4444",
                 sophos_api_key="test-key")
    return SophosConnector(
        session=session or _FakeSession(_payloads())).discover(cfg)


def _nodes(t, label):
    return {n.id: n for n in t.nodes if label in n.all_labels()}


def test_sophos_maps_firewall_interfaces_zones():
    session = _FakeSession(_payloads())
    t = _discover(session)
    fw = _nodes(t, "Firewall")
    assert list(fw) == ["device:fw.example.com"]
    assert fw["device:fw.example.com"].props["status"] == "up"
    # Bearer key on every call, base path appended once.
    assert all(h["Authorization"] == "Bearer test-key"
               for _, h in session.calls)
    assert all("/api/firewall-config/v1/" in u
               for u, _ in session.calls)

    ifaces = _nodes(t, "Interface")
    assert ifaces["interface:fw.example.com:Port1"].props[
        "status"] == "up"
    assert ifaces["interface:fw.example.com:Port1"].props[
        "mtu"] == 1500
    # No reported state -> no invented status.
    assert "status" not in ifaces[
        "interface:fw.example.com:Port2"].props
    assert ifaces["interface:fw.example.com:Port3"].props[
        "status"] == "down"
    ips = _nodes(t, "IPAddress")
    assert "ip:192.168.1.1" in ips and "ip:203.0.113.2" in ips
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("IN_ZONE", "interface:fw.example.com:Port1",
            "zone:fw.example.com:LAN") in rels
    assert ("HAS_IP_ADDRESS", "interface:fw.example.com:Port1",
            "ip:192.168.1.1") in rels


def test_sophos_rules_nat_and_vpn_status_honesty():
    t = _discover()
    rules = _nodes(t, "FirewallRule")
    assert rules["rule:fw.example.com:LAN to WAN"].props[
        "action"] == "accept"
    assert "[disabled]" in rules[
        "rule:fw.example.com:Block WAN"].props["description"]
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    # Enabled accept mints zone DEPENDS_ON; disabled drop does not.
    assert ("DEPENDS_ON", "zone:fw.example.com:LAN",
            "zone:fw.example.com:WAN") in rels
    assert ("DEPENDS_ON", "zone:fw.example.com:WAN",
            "zone:fw.example.com:LAN") not in rels

    nat = _nodes(t, "NATRule")
    assert nat["nat:fw.example.com:Masquerade"].props[
        "sourceTranslation"] == "MASQ"

    tunnels = _nodes(t, "VPNTunnel")
    assert tunnels["link:fw.example.com:branch-vpn"].props[
        "status"] == "up"
    # Configured, state unreported: degraded, never up.
    assert tunnels["link:fw.example.com:idle-vpn"].props[
        "status"] == "degraded"
    # Disabled wins over a stale active report.
    assert tunnels["link:fw.example.com:off-vpn"].props[
        "status"] == "down"


def test_sophos_partial_404_tolerated_all_404_raises():
    payloads = _payloads()
    del payloads["/vpn/ipsec-connections"]
    t = _discover(_FakeSession(payloads))
    assert not _nodes(t, "VPNTunnel")
    assert _nodes(t, "FirewallRule")

    with pytest.raises(ConnectorError, match="SFOS 23"):
        _discover(_FakeSession({}))


def test_sophos_auth_rejected_and_missing_env():
    with pytest.raises(ConnectorError, match="rejected"):
        _discover(_FakeSession(_payloads(), status=401))
    with pytest.raises(ConnectorError, match="SOPHOS_URL"):
        SophosConnector(session=_FakeSession({})).discover(Config())


def test_sophos_export_conforms():
    t = _discover()
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms
