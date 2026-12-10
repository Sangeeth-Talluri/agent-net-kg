"""OPNsense connector tests, against a fake OPNsense API."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.opnsense import OPNsenseConnector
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
    """Fake OPNsense API: path suffix -> JSON payload. Both GET and
    POST (the filter search endpoint is a POST)."""

    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status

    def _match(self, url):
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)

    def get(self, url, headers=None, timeout=None):
        return self._match(url)

    def post(self, url, headers=None, json=None, timeout=None):
        return self._match(url)


def _payloads():
    return {
        "/api/core/firmware/status": {
            "product_version": "25.7", "product_latest": "25.7"},
        "/api/core/system/status": {
            "cpu": 12, "memory": 45, "uptime": 86400},
        # Dict keyed by interface name, the assumed interfacesInfo
        # shape (a list is tolerated too).
        "/api/interfaces/overview/interfacesInfo": {
            "wan": {"name": "wan", "status": "up",
                    "addr": "203.0.113.1", "mtu": 1500},
            "lan": {"name": "lan", "status": "up",
                    "addr": "10.0.0.1", "mtu": 1500},
            "opt1": {"name": "opt1", "status": "down",
                     "addr": "0.0.0.0", "mtu": 1500},
        },
        "/api/firewall/filter/searchRule": {"rows": [
            {"uuid": "11111111-1111-1111-1111-111111111111",
             "enabled": "1", "action": "pass", "interface": "lan",
             "ipprotocol": "inet", "protocol": "tcp",
             "source_net": "lan", "destination_net": "any",
             "destination_port": "443", "description": "LAN to web",
             "sequence": "1"},
            {"uuid": "22222222-2222-2222-2222-222222222222",
             "enabled": "0", "action": "block", "interface": "opt1",
             "ipprotocol": "inet", "protocol": "any",
             "source_net": "opt1", "destination_net": "any",
             "destination_port": "", "description": "Block DMZ out",
             "sequence": "2"},
        ], "total": 2},
        # source_nat / WireGuard field shapes are unverified — the
        # fixture uses the plausible field names from the survey.
        "/api/firewall/source_nat/searchItem": {"rows": [
            {"uuid": "33333333-3333-3333-3333-333333333333",
             "enabled": "1", "interface": "wan",
             "source": "10.0.0.0/24", "destination": "any",
             "target": "203.0.113.1", "description": "LAN outbound NAT"},
        ]},
        "/api/wireguard/client/searchClient": {"rows": [
            {"name": "peer-laptop", "endpoint": "198.51.100.5:51820",
             "tunneladdress": "10.6.0.2/32"},
        ]},
    }


def _config():
    return Config(opnsense_url="https://opn-01.example",
                  opnsense_api_key="key",
                  opnsense_api_secret="secret")


def test_opnsense_maps_firewall_interfaces_rules_nat_wireguard():
    t = OPNsenseConnector(
        _FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    fw = by_id["device:opn-01.example"]
    assert fw.label == "Firewall"
    assert "NetworkDevice" in fw.labels
    assert fw.props["hostname"] == "opn-01.example"
    assert fw.props["firmwareVersion"] == "25.7"
    assert fw.props["status"] == "up"

    assert by_id["interface:opn-01.example:wan"].props["status"] == "up"
    assert by_id["interface:opn-01.example:wan"].props["mtu"] == 1500
    assert by_id["interface:opn-01.example:opt1"].props["status"] == "down"
    assert by_id["ip:203.0.113.1"].label == "IPAddress"
    assert by_id["ip:203.0.113.1"].props[
        "ipAddressValue"] == "203.0.113.1"
    # 0.0.0.0 (unaddressed interface) gets no IP node.
    assert "ip:0.0.0.0" not in by_id

    assert by_id["policy:opn-01.example:filter"].label == "FirewallPolicy"
    allow = by_id["rule:opn-01.example:11111111-1111-1111-1111-111111111111"]
    assert allow.props["action"] == "pass"
    assert allow.props["name"] == "LAN to web"
    assert "interface: lan" in allow.props["description"]
    assert "lan -> any" in allow.props["description"]
    assert "port: 443" in allow.props["description"]
    assert "sequence: 1" in allow.props["description"]
    deny = by_id["rule:opn-01.example:22222222-2222-2222-2222-222222222222"]
    assert deny.props["action"] == "block"
    assert "[disabled]" in deny.props["description"]

    nat = by_id["nat:opn-01.example:33333333-3333-3333-3333-333333333333"]
    assert nat.label == "NATRule"
    assert nat.props["action"] == "nat"
    assert "10.0.0.0/24 -> any" in nat.props["description"]
    assert "target: 203.0.113.1" in nat.props["description"]

    tunnel = by_id["link:opn-01.example:peer-laptop"]
    assert tunnel.label == "VPNTunnel"
    assert "Link" in tunnel.labels
    assert tunnel.props["status"] == "up"
    assert "198.51.100.5:51820" in tunnel.props["description"]

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:opn-01.example",
            "interface:opn-01.example:wan") in rels
    assert ("HAS_IP_ADDRESS", "interface:opn-01.example:wan",
            "ip:203.0.113.1") in rels
    assert ("APPLIES_TO", "policy:opn-01.example:filter",
            "device:opn-01.example") in rels
    assert ("ENFORCED_BY",
            "rule:opn-01.example:11111111-1111-1111-1111-111111111111",
            "policy:opn-01.example:filter") in rels
    assert ("APPLIES_TO",
            "rule:opn-01.example:11111111-1111-1111-1111-111111111111",
            "interface:opn-01.example:lan") in rels
    assert ("ENFORCED_BY",
            "nat:opn-01.example:33333333-3333-3333-3333-333333333333",
            "policy:opn-01.example:filter") in rels
    assert ("TERMINATES_AT", "link:opn-01.example:peer-laptop",
            "device:opn-01.example") in rels
    assert all(n.props.get("discoverySource") == "OPNsense API"
               for n in t.nodes)


def test_opnsense_export_conforms():
    t = OPNsenseConnector(
        _FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_opnsense_missing_credentials():
    try:
        OPNsenseConnector().discover(Config())
    except ConnectorError as exc:
        assert "OPNSENSE_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_opnsense_rejected_key():
    try:
        OPNsenseConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_opnsense_optional_endpoints_missing():
    """A box without the source_nat / WireGuard modules still
    discovers: the [U] endpoints are 404-tolerant."""
    payloads = {k: v for k, v in _payloads().items()
                if "source_nat" not in k and "wireguard" not in k}
    t = OPNsenseConnector(_FakeSession(payloads)).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert "device:opn-01.example" in by_id
    assert "rule:opn-01.example:11111111-1111-1111-1111-111111111111" \
        in by_id
    assert not any(n.label == "NATRule" for n in t.nodes)
    assert not any(n.label == "VPNTunnel" for n in t.nodes)
