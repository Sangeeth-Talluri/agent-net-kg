"""pfSense connector tests, against a fake pfrest API v2."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.pfsense import PfSenseConnector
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


def _envelope(data):
    return {"status": "ok", "code": 200, "return": 0, "message": "",
            "data": data}


class _FakeSession:
    """Fake pfrest API v2. Payloads are keyed by path suffix.
    ``status`` applies to every call (401 proves the key is sent,
    since the fake rejects a wrong key). ``wg_404`` makes the
    WireGuard endpoint return 404."""

    def __init__(self, payloads, status=200, wg_404=False):
        self._payloads = payloads
        self._status = status
        self._wg_404 = wg_404

    def get(self, url, headers=None, timeout=None):
        if (headers or {}).get("X-API-Key") != "key-123":
            return _FakeResponse({}, status=401)
        if self._wg_404 and url.endswith("/vpn/wireguard/tunnels"):
            return _FakeResponse({}, status=404)
        for suffix in sorted(self._payloads, key=len, reverse=True):
            if url.endswith(suffix):
                return _FakeResponse(
                    _envelope(self._payloads[suffix]), self._status)
        return _FakeResponse({}, status=404)


def _payloads():
    return {
        "/api/v2/status/system": {
            "hostname": "fw-01.example", "version": "2.8.1",
            "platform": "pfSense", "serial": "ABC123",
            "uptime": "10 days"},
        "/api/v2/status/interfaces": {
            "wan": {"name": "wan", "descr": "WAN", "status": "up",
                    "ipaddr": "203.0.113.1", "subnet": "24",
                    "mtu": 1500},
            "lan": {"name": "lan", "descr": "LAN", "status": "up",
                    "ipaddr": "10.0.0.1", "subnet": "24", "mtu": 1500},
            "opt1": {"name": "opt1", "descr": "DMZ", "status": "down",
                     "ipaddr": "", "mtu": 1500},
        },
        "/api/v2/status/gateways": [
            {"name": "WAN_DHCP", "interface": "wan",
             "gateway": "203.0.113.254", "status": "online",
             "delay": 12.4, "loss": 0.0},
            {"name": "WAN2", "interface": "opt1",
             "gateway": "198.51.100.1", "status": "down",
             "delay": 0, "loss": 100.0},
        ],
        "/api/v2/firewall/rules": [
            {"id": "0", "interface": "wan", "action": "pass",
             "protocol": "tcp", "src": "any", "dst": "10.0.0.10",
             "dport": "443", "descr": "allow-https",
             "disabled": False},
            {"id": "1", "interface": "lan", "action": "block",
             "protocol": "any", "src": "any", "dst": "any",
             "descr": "block-all", "disabled": True},
        ],
        "/api/v2/firewall/nat/port_forwards": [
            {"id": "0", "interface": "wan", "protocol": "tcp",
             "src": "any", "dst": "203.0.113.1", "dstport": "443",
             "target": "10.0.0.10", "localport": "443",
             "descr": "https-forward", "disabled": False},
        ],
        "/api/v2/firewall/nat/outbound/mappings": [
            {"id": "0", "interface": "wan", "source": "10.0.0.0/24",
             "target": "203.0.113.1", "descr": "lan-out",
             "disabled": False},
        ],
        "/api/v2/firewall/nat/one_to_one/mappings": [
            {"id": "0", "interface": "wan", "internal": "10.0.0.10",
             "external": "203.0.113.10", "descr": "dmz-1to1",
             "disabled": False},
        ],
        "/api/v2/routing/static_routes": [
            {"destination": "10.2.0.0/16", "gateway": "10.0.0.254",
             "interface": "lan", "descr": "branch-route",
             "disabled": False},
            {"destination": "10.3.0.0/16", "gateway": "10.0.0.253",
             "interface": "lan", "descr": "old-route",
             "disabled": True},
        ],
        "/api/v2/status/ipsec/sas": [
            {"id": "sa-1", "local": "203.0.113.1",
             "remote": "198.51.100.10", "status": "ESTABLISHED"},
            {"id": "sa-2", "local": "203.0.113.1",
             "remote": "198.51.100.11", "status": "CONNECTING"},
        ],
        "/api/v2/vpn/wireguard/tunnels": [
            {"name": "wg-office", "enabled": True,
             "peers": [{"name": "laptop-1"}, {"name": "phone-1"}]},
        ],
    }


def _config():
    return Config(pfsense_url="https://fw-01.example",
                  pfsense_api_key="key-123")


def test_pfsense_maps_system_interfaces_gateways_rules_nat_routes_vpn():
    t = PfSenseConnector(_FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    fw = by_id["device:fw-01.example"]
    assert fw.label == "Firewall"
    assert "NetworkDevice" in fw.labels
    assert fw.props["hostname"] == "fw-01.example"
    assert fw.props["model"] == "pfSense"
    assert fw.props["firmwareVersion"] == "2.8.1"
    assert fw.props["status"] == "up"
    assert "ABC123" in fw.props["description"]

    assert by_id["interface:fw-01.example:wan"].props["status"] == "up"
    assert by_id["interface:fw-01.example:wan"].props["mtu"] == 1500
    assert by_id["interface:fw-01.example:opt1"].props["status"] == "down"
    assert by_id["ip:203.0.113.1"].props[
        "ipAddressValue"] == "203.0.113.1"
    assert by_id["ip:10.0.0.1"].label == "IPAddress"

    gw = by_id["link:WAN_DHCP"]
    assert gw.label == "Link"
    assert gw.props["status"] == "up"
    assert "latency: 12.4 ms" in gw.props["description"]
    assert "loss: 0.0%" in gw.props["description"]
    assert by_id["link:WAN2"].props["status"] == "down"

    assert by_id["policy:pfSense"].label == "FirewallPolicy"
    allow = by_id["rule:pfSense:allow-https"]
    assert allow.props["action"] == "allow"
    assert "interface: wan" in allow.props["description"]
    assert "any -> 10.0.0.10" in allow.props["description"]
    assert "tcp 443" in allow.props["description"]
    deny = by_id["rule:pfSense:block-all"]
    assert deny.props["action"] == "deny"
    assert "[disabled]" in deny.props["description"]

    assert by_id["policy:pfSense NAT"].label == "FirewallPolicy"
    pf = by_id["nat:pfSense:port-forward:https-forward"]
    assert pf.label == "NATRule"
    assert pf.props["action"] == "nat"
    assert "target: 10.0.0.10:443" in pf.props["description"]
    out = by_id["nat:pfSense:outbound:lan-out"]
    assert "source: 10.0.0.0/24" in out.props["description"]
    oto = by_id["nat:pfSense:one-to-one:dmz-1to1"]
    assert "internal: 10.0.0.10" in oto.props["description"]
    assert "external: 203.0.113.10" in oto.props["description"]

    route = by_id["route:fw-01.example:branch-route"]
    assert route.label == "Route"
    assert route.props["destination"] == "10.2.0.0/16"
    assert route.props["nextHop"] == "10.0.0.254"
    # Disabled routes are skipped.
    assert "route:fw-01.example:old-route" not in by_id

    ipsec = by_id["vpn:ipsec:sa-1"]
    assert ipsec.label == "VPNTunnel"
    assert ipsec.props["status"] == "up"
    assert ipsec.props["name"] == "198.51.100.10"
    assert by_id["vpn:ipsec:sa-2"].props["status"] == "down"
    wg = by_id["vpn:wireguard:wg-office"]
    assert wg.label == "VPNTunnel"
    assert wg.props["status"] == "up"
    assert "laptop-1" in wg.props["description"]
    assert "phone-1" in wg.props["description"]

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:fw-01.example",
            "interface:fw-01.example:wan") in rels
    assert ("HAS_IP_ADDRESS", "interface:fw-01.example:wan",
            "ip:203.0.113.1") in rels
    assert ("CONNECTS_TO", "interface:fw-01.example:wan",
            "link:WAN_DHCP") in rels
    assert ("ENFORCED_BY", "rule:pfSense:allow-https",
            "policy:pfSense") in rels
    assert ("ENFORCED_BY", "nat:pfSense:port-forward:https-forward",
            "policy:pfSense NAT") in rels
    assert ("HAS_ROUTE", "device:fw-01.example",
            "route:fw-01.example:branch-route") in rels
    assert ("ROUTES_VIA", "route:fw-01.example:branch-route",
            "interface:fw-01.example:lan") in rels
    assert ("TERMINATES_AT", "vpn:ipsec:sa-1",
            "device:fw-01.example") in rels
    assert ("TERMINATES_AT", "vpn:wireguard:wg-office",
            "device:fw-01.example") in rels
    assert all(n.props.get("discoverySource") == "pfSense API"
               for n in t.nodes)


def test_pfsense_wireguard_404_tolerated():
    t = PfSenseConnector(
        _FakeSession(_payloads(), wg_404=True)).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    assert "vpn:wireguard:wg-office" not in by_id
    assert "vpn:ipsec:sa-1" in by_id


def test_pfsense_export_conforms():
    t = PfSenseConnector(_FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_pfsense_missing_credentials():
    try:
        PfSenseConnector().discover(Config())
    except ConnectorError as exc:
        assert "PFSENSE_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_pfsense_rejected_credentials():
    try:
        PfSenseConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
