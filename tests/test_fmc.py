"""Cisco FMC connector tests, against a fake FMC API."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.fmc import FMCConnector
from kg_builder.export import export_topology


class _FakeResponse:
    def __init__(self, payload=None, status=200, headers=None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    """Fake FMC API. Payloads are keyed by path suffix; a payload
    that is a list is a sequence of pages, picked by the ``offset``
    request param. ``fail`` is (suffix, status) for one endpoint.
    ``posts`` records every POST url, so tests can check the token
    was revoked; ``revoke_fails`` makes the revoke raise, which must
    never fail discovery."""

    def __init__(self, payloads, status=200, fail=None,
                 revoke_fails=False):
        self._payloads = payloads
        self._status = status
        self._fail = fail
        self._revoke_fails = revoke_fails
        self.posts: list[str] = []

    def post(self, url, auth=None, data=None, headers=None, timeout=None):
        self.posts.append(url)
        if url.endswith("/auth/generatetoken"):
            return _FakeResponse(
                None, self._status,
                headers={"X-auth-access-token": "token-abc",
                         "DOMAIN_UUID": "domain-uuid-1"})
        if url.endswith("/auth/revokeaccess"):
            if self._revoke_fails:
                raise RuntimeError("revoke failed")
            return _FakeResponse(None, 204)
        return _FakeResponse({}, status=404)

    def get(self, url, headers=None, params=None, timeout=None):
        if self._fail and url.endswith(self._fail[0]):
            return _FakeResponse({}, status=self._fail[1])
        offset = (params or {}).get("offset", 0)
        for suffix in sorted(self._payloads, key=len, reverse=True):
            if url.endswith(suffix):
                payload = self._payloads[suffix]
                if isinstance(payload, list):
                    page = payload[min(offset, len(payload) - 1)]
                    return _FakeResponse(page, self._status)
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)


def _page(items, count, offset=0):
    return {"items": items,
            "paging": {"offset": offset, "limit": 1000,
                       "count": count, "pages": 2}}


def _payloads():
    dev1 = {"id": "dev-uuid-1", "name": "FTD-01",
            "hostName": "ftd-01.example", "model": "Firepower 1120",
            "sw_version": "7.4.0", "healthStatus": "green",
            "deviceGroup": "branch",
            "accessPolicy": {"id": "pol-uuid-1",
                             "name": "Branch-Access",
                             "type": "AccessPolicy"}}
    dev2 = {"id": "dev-uuid-2", "name": "FTD-02",
            "hostName": "ftd-02.example", "model": "Firepower 1120",
            "sw_version": "7.4.0", "healthStatus": "yellow",
            "deviceGroup": "branch"}
    return {
        # Two pages of one device each, to exercise pagination.
        "/devices/devicerecords": [
            _page([dev1], 2, offset=0),
            _page([dev2], 2, offset=1),
        ],
        "/object/securityzones": _page([
            {"name": "outside", "interfaceMode": "routed"},
            {"name": "inside", "interfaceMode": "routed"},
        ], 2),
        "/devices/devicerecords/dev-uuid-1/physicalinterfaces": _page([
            {"name": "GigabitEthernet0/0", "ifName": "outside",
             "enabled": True, "MTU": 1500,
             "ipv4": {"static": {"address": "203.0.113.1",
                                 "netmask": "24"}},
             "securityZone": {"name": "outside"}},
            {"name": "GigabitEthernet0/1", "ifName": "inside",
             "enabled": True, "MTU": 1500,
             "ipv4": {"static": {"address": "10.0.0.1",
                                 "netmask": "24"}},
             "securityZone": {"name": "inside"}},
        ], 2),
        "/devices/devicerecords/dev-uuid-1/subinterfaces": _page([], 0),
        "/devices/devicerecords/dev-uuid-1/etherchannelinterfaces":
            _page([], 0),
        "/devices/devicerecords/dev-uuid-2/physicalinterfaces": _page([
            {"name": "GigabitEthernet0/0", "ifName": "outside",
             "enabled": False, "MTU": 1500, "ipv4": {},
             "securityZone": {"name": "outside"}},
        ], 1),
        "/devices/devicerecords/dev-uuid-2/subinterfaces": _page([], 0),
        "/devices/devicerecords/dev-uuid-2/etherchannelinterfaces":
            _page([], 0),
        "/devices/devicerecords/dev-uuid-1/routing/staticroutes": _page([
            {"id": "route-uuid-1", "name": "default-route",
             "interfaceName": "outside",
             "selectedNetworks": [{"name": "any-ipv4",
                                   "value": "0.0.0.0/0"}],
             "gateway": {"name": "isp-gw", "value": "203.0.113.254"},
             "metric": 1},
            {"id": "route-uuid-2", "name": "lan-route",
             "interfaceName": "inside",
             "selectedNetworks": [{"name": "lan-net",
                                   "value": "10.2.0.0/16"}],
             "gateway": {"name": "lan-gw", "value": "10.0.0.254"},
             "metric": 1},
            {"id": "route-uuid-3", "name": "no-destination",
             "interfaceName": "outside", "selectedNetworks": []},
        ], 3),
        "/devices/devicerecords/dev-uuid-2/routing/staticroutes":
            _page([], 0),
        "/devices/devicerecords/dev-uuid-1/routing/bgpgeneralsettings":
            _page([{"asNumber": 65001}], 1),
        "/devices/devicerecords/dev-uuid-2/routing/bgpgeneralsettings":
            _page([], 0),
        "/devices/devicerecords/dev-uuid-1/routing/bgp": _page([
            {"neighbors": [
                {"ipAddress": "203.0.113.2", "remoteAs": 65002,
                 "enabled": True},
                {"ipAddress": "203.0.113.3", "remoteAs": 65003,
                 "enabled": False},
                {"enabled": True},  # no address: skipped, not invented
            ]},
        ], 1),
        "/devices/devicerecords/dev-uuid-2/routing/bgp": _page([], 0),
        "/policy/accesspolicies": _page([
            {"id": "pol-uuid-1", "name": "Branch-Access"},
        ], 1),
        "/policy/accesspolicies/pol-uuid-1/accessrules": _page([
            {"id": "rule-uuid-1", "name": "allow-web", "action": "ALLOW",
             "sourceZones": [{"name": "inside"}],
             "destinationZones": [{"name": "outside"}],
             "sourceNetworks": [{"name": "LAN-net"}],
             "destinationNetworks": [{"name": "any"}],
             "sourcePorts": [{"name": "any"}],
             "destinationPorts": [{"name": "HTTPS"}],
             "enabled": True, "rulePosition": 1, "hitCounts": 4821},
            {"id": "rule-uuid-2", "name": "block-p2p", "action": "BLOCK",
             "sourceZones": [{"name": "inside"}],
             "destinationZones": [{"name": "outside"}],
             "sourceNetworks": [{"name": "any"}],
             "destinationNetworks": [{"name": "any"}],
             "enabled": False, "rulePosition": 2},
        ], 2),
        "/policy/natpolicies": _page([
            {"id": "nat-uuid-1", "name": "Branch-NAT"},
        ], 1),
        "/policy/natpolicies/nat-uuid-1/natmanualrules": _page([
            {"id": "natrule-uuid-1", "name": "inside-out",
             "sourceInterface": {"name": "inside"},
             "destinationInterface": {"name": "outside"},
             "originalSource": {"name": "LAN-net"},
             "translatedSource": {"name": "outside-ip"},
             "enabled": True},
        ], 1),
        "/policy/natpolicies/nat-uuid-1/autonatrules": _page([], 0),
        "/policy/ftds2svpns": _page([
            {"id": "vpn-uuid-1", "name": "Branch-DC-VPN"},
        ], 1),
        "/policy/ftds2svpns/vpn-uuid-1/endpoints": _page([
            {"device": {"name": "FTD-01"},
             "interface": {"name": "outside"}},
            {"device": {"name": "FTD-02"},
             "interface": {"name": "outside"}},
        ], 2),
    }


def _config():
    return Config(fmc_url="https://fmc-01.example",
                  fmc_username="api-user", fmc_password="secret")


def test_fmc_maps_devices_interfaces_zones_policies_rules_nat():
    session = _FakeSession(_payloads())
    t = FMCConnector(session).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    # Pagination: both devices fetched across two pages.
    fw1 = by_id["device:ftd-01.example"]
    assert fw1.label == "Firewall"
    assert "NetworkDevice" in fw1.labels
    assert fw1.props["hostname"] == "ftd-01.example"
    assert fw1.props["model"] == "Firepower 1120"
    assert fw1.props["firmwareVersion"] == "7.4.0"
    assert fw1.props["status"] == "up"
    assert "branch" in fw1.props["description"]
    fw2 = by_id["device:ftd-02.example"]
    assert fw2.props["status"] == "degraded"  # yellow health

    assert by_id["interface:ftd-01.example:outside"].props["status"] == "up"
    assert by_id["interface:ftd-01.example:outside"].props["mtu"] == 1500
    assert by_id["interface:ftd-02.example:outside"].props["status"] == "down"
    assert by_id["ip:203.0.113.1"].label == "IPAddress"
    assert by_id["ip:203.0.113.1"].props[
        "ipAddressValue"] == "203.0.113.1"
    # Disabled interface with no address gets no IP node.
    assert "ip:0.0.0.0" not in by_id

    assert by_id["zone:outside"].label == "SecurityZone"
    assert by_id["zone:inside"].label == "SecurityZone"

    assert by_id["policy:Branch-Access"].label == "FirewallPolicy"
    allow = by_id["rule:Branch-Access:allow-web"]
    assert allow.props["action"] == "allow"
    assert "inside -> outside" in allow.props["description"]
    assert "LAN-net -> any" in allow.props["description"]
    assert "HTTPS" in allow.props["description"]
    assert "hits: 4821" in allow.props["description"]
    assert "position: 1" in allow.props["description"]
    deny = by_id["rule:Branch-Access:block-p2p"]
    assert deny.props["action"] == "block"
    assert "[disabled]" in deny.props["description"]

    nat = by_id["nat:Branch-NAT:inside-out"]
    assert nat.label == "NATRule"
    assert nat.props["action"] == "nat"
    assert "originalSource: LAN-net" in nat.props["description"]
    assert "translatedSource: outside-ip" in nat.props["description"]

    # The token is revoked when discovery finishes.
    assert any(u.endswith("/auth/revokeaccess") for u in session.posts)

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:ftd-01.example",
            "interface:ftd-01.example:outside") in rels
    assert ("HAS_IP_ADDRESS", "interface:ftd-01.example:outside",
            "ip:203.0.113.1") in rels
    assert ("IN_ZONE", "interface:ftd-01.example:outside",
            "zone:outside") in rels
    assert ("IN_ZONE", "interface:ftd-01.example:inside",
            "zone:inside") in rels
    assert ("ENFORCED_BY", "rule:Branch-Access:allow-web",
            "policy:Branch-Access") in rels
    assert ("ENFORCED_BY", "nat:Branch-NAT:inside-out",
            "policy:Branch-NAT") in rels
    assert all(n.props.get("discoverySource") == "FMC API"
               for n in t.nodes)


def test_fmc_policy_assignment_routes_bgp_vpn():
    t = FMCConnector(_FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}

    # Policy-to-device assignment from the device accessPolicy ref.
    assert ("APPLIES_TO", "policy:Branch-Access",
            "device:ftd-01.example") in rels
    assert not any(r[0] == "APPLIES_TO"
                   and r[2] == "device:ftd-02.example" for r in rels)

    # Static routes: destination is the prefix value, not the label.
    default = by_id["route:ftd-01.example:default-route"]
    assert default.label == "Route"
    assert default.props["destination"] == "0.0.0.0/0"
    assert default.props["nextHop"] == "203.0.113.254"
    assert default.props["metric"] == 1
    lan = by_id["route:ftd-01.example:lan-route"]
    assert lan.props["destination"] == "10.2.0.0/16"
    assert lan.props["nextHop"] == "10.0.0.254"
    # A route with no destination is skipped, not invented.
    assert "route:ftd-01.example:no-destination" not in by_id
    assert ("HAS_ROUTE", "device:ftd-01.example",
            "route:ftd-01.example:default-route") in rels
    assert ("ROUTES_VIA", "route:ftd-01.example:default-route",
            "interface:ftd-01.example:outside") in rels
    assert ("ROUTES_VIA", "route:ftd-01.example:lan-route",
            "interface:ftd-01.example:inside") in rels

    # BGP peers from the address-family model.
    up = by_id["bgp:ftd-01.example:203.0.113.2"]
    assert up.label == "BGPPeer"
    assert up.props["status"] == "up"
    assert up.props["asn"] == 65002
    assert "local AS 65001" in up.props["description"]
    assert "remote AS 65002" in up.props["description"]
    down = by_id["bgp:ftd-01.example:203.0.113.3"]
    assert down.props["status"] == "down"
    assert down.props["asn"] == 65003
    # A neighbour with no address is skipped, not invented.
    assert len([n for n in t.nodes if n.label == "BGPPeer"]) == 2
    assert ("HAS_BGP_SESSION", "device:ftd-01.example",
            "bgp:ftd-01.example:203.0.113.2") in rels

    # Site-to-site VPN topology with both endpoints resolved.
    vpn = by_id["vpn:Branch-DC-VPN"]
    assert vpn.label == "VPNTunnel"
    assert vpn.props["status"] == "up"
    assert "FTD-01 (outside)" in vpn.props["description"]
    assert "FTD-02 (outside)" in vpn.props["description"]
    assert ("TERMINATES_AT", "vpn:Branch-DC-VPN",
            "device:ftd-01.example") in rels
    assert ("TERMINATES_AT", "vpn:Branch-DC-VPN",
            "device:ftd-02.example") in rels


def test_fmc_revoke_failure_does_not_fail_discovery():
    t = FMCConnector(
        _FakeSession(_payloads(), revoke_fails=True)).discover(_config())
    assert any(n.label == "Firewall" for n in t.nodes)


def test_fmc_export_conforms():
    t = FMCConnector(_FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_fmc_missing_credentials():
    try:
        FMCConnector().discover(Config())
    except ConnectorError as exc:
        assert "FMC_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_fmc_rejected_credentials():
    try:
        FMCConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_fmc_rate_limit():
    try:
        FMCConnector(_FakeSession(
            _payloads(), fail=("/policy/accesspolicies", 429))
        ).discover(_config())
    except ConnectorError as exc:
        assert "rate limit" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
