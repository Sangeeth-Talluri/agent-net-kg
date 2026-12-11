"""Juniper SRX connector tests, against a fake Junos REST API.

The fake payloads use Junos's two real JSON encodings: operational
output wraps leaves as ``[{"data": value}]``; configuration output
uses plain leaves, lists, and ``[null]`` presence statements.
"""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.juniper_srx import JuniperSRXConnector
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
    """Fake Junos REST API: RPC name suffix -> JSON payload."""

    def __init__(self, payloads, status=200, fail_sa=False):
        self._payloads = payloads
        self._status = status
        self._fail_sa = fail_sa
        self.calls = []

    def post(self, url, auth=None, headers=None, data=None,
             timeout=None, verify=None):
        self.calls.append((url, auth, headers, data))
        if self._fail_sa and "ipsec-security-associations" in url:
            return _FakeResponse({}, status=404)
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)


def _leaf(value):
    return [{"data": value}]


def _payloads():
    return {
        "/rpc/get-system-information": {
            "system-information": [{
                "host-name": _leaf("srx-branch-01"),
                "product-model": _leaf("srx345"),
                "os-version": _leaf("23.4R1.9"),
                "serial-number": _leaf("ABC123"),
            }]},
        "/rpc/get-interface-information": {
            "interface-information": [{
                "physical-interface": [
                    {"name": _leaf("ge-0/0/0"),
                     "admin-status": _leaf("up"),
                     "oper-status": _leaf("up"),
                     "mtu": _leaf("1500"),
                     "logical-interface": [
                         {"name": _leaf("ge-0/0/0.0"),
                          "address-family": [
                              {"address-family-name": _leaf("inet"),
                               "interface-address": [
                                   {"ifa-local":
                                    _leaf("203.0.113.2/30")}]}]}]},
                    {"name": _leaf("ge-0/0/1"),
                     "admin-status": _leaf("up"),
                     "oper-status": _leaf("up"),
                     "logical-interface": [
                         {"name": _leaf("ge-0/0/1.0"),
                          "address-family": [
                              {"address-family-name": _leaf("inet"),
                               "interface-address": [
                                   {"ifa-local":
                                    _leaf("10.1.1.1/24")}]}]}]},
                    {"name": _leaf("ge-0/0/2"),
                     "admin-status": _leaf("down"),
                     "oper-status": _leaf("down"),
                     "logical-interface": [
                         {"name": _leaf("ge-0/0/2.0")}]},
                    {"name": _leaf("st0"),
                     "admin-status": _leaf("up"),
                     "oper-status": _leaf("up"),
                     "logical-interface": [
                         {"name": _leaf("st0.0")}]},
                ]}]},
        "/rpc/get-configuration": {
            "configuration": {
                "security": {
                    "zones": {"security-zone": [
                        {"name": "trust",
                         "interfaces": [{"name": "ge-0/0/1.0"}]},
                        {"name": "untrust",
                         "interfaces": [{"name": "ge-0/0/0.0"}]},
                        {"name": "vpn",
                         "interfaces": [{"name": "st0.0"}]},
                    ]},
                    "policies": {"policy": [
                        {"from-zone-name": "trust",
                         "to-zone-name": "untrust",
                         "policy": [
                             {"name": "allow-web",
                              "match": {
                                  "source-address": ["lan-net"],
                                  "destination-address": ["any"],
                                  "application": ["junos-http",
                                                  "junos-https"]},
                              "then": {"permit": [None],
                                       "log": {"session-init": [None]}}},
                             {"name": "old-rule",
                              "@": {"inactive": True},
                              "match": {"source-address": ["any"],
                                        "destination-address": ["any"],
                                        "application": ["any"]},
                              "then": {"deny": [None]}},
                         ]},
                    ]},
                    "nat": {
                        "source": {"rule-set": [
                            {"name": "trust-to-untrust",
                             "from": {"zone": ["trust"]},
                             "to": {"zone": ["untrust"]},
                             "rule": [
                                 {"name": "hide-lan",
                                  "match": {
                                      "source-address": ["10.1.1.0/24"],
                                      "destination-address": ["0.0.0.0/0"]},
                                  "then": {"source-nat": {
                                      "interface": [None]}}}]}]},
                        "destination": {"rule-set": [
                            {"name": "inbound",
                             "from": {"zone": ["untrust"]},
                             "rule": [
                                 {"name": "web-dnat",
                                  "match": {
                                      "destination-address":
                                          ["203.0.113.10/32"]},
                                  "then": {"destination-nat": {
                                      "pool": {
                                          "pool-name": "web-pool"}}}}]}]},
                    },
                    "ike": {"gateway": [
                        {"name": "gw-hq", "address": "198.51.100.1",
                         "external-interface": "ge-0/0/0.0"},
                        {"name": "gw-dr", "address": "198.51.100.2"},
                    ]},
                    "ipsec": {"vpn": [
                        {"name": "vpn-hq", "bind-interface": "st0.0",
                         "ike": {"gateway": "gw-hq"}},
                        {"name": "vpn-dr",
                         "ike": {"gateway": "gw-dr"}},
                    ]},
                },
                "routing-options": {"static": {"route": [
                    {"name": "0.0.0.0/0", "next-hop": "203.0.113.1"},
                ]}},
                "protocols": {"bgp": {"group": [
                    {"name": "hq", "peer-as": "65001",
                     "neighbor": [{"name": "10.255.0.1"},
                                  {"name": "10.255.0.2",
                                   "shutdown": [None]}]},
                ]}},
            }},
        "/rpc/get-ipsec-security-associations-information": {
            "ipsec-security-associations-information": [{
                "ipsec-security-associations": [{
                    "ipsec-security-association": [
                        {"vpn-name": _leaf("vpn-hq"),
                         "sa-state": _leaf("installed")},
                    ]}]}]},
    }


def _config():
    return Config(juniper_srx_url="https://srx.example:3443",
                  juniper_srx_username="api-read",
                  juniper_srx_password="secret")


def test_juniper_srx_maps_firewall_zones_policies_nat_vpn():
    session = _FakeSession(_payloads())
    t = JuniperSRXConnector(session).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    fw = by_id["device:srx-branch-01"]
    assert fw.label == "Firewall"
    assert "NetworkDevice" in fw.labels
    assert fw.props["model"] == "srx345"
    assert fw.props["firmwareVersion"] == "23.4R1.9"
    assert fw.props["serialNumber"] == "ABC123"

    wan = by_id["interface:srx-branch-01:ge-0/0/0.0"]
    assert wan.props["status"] == "up"
    assert wan.props["mtu"] == 1500
    assert by_id["ip:203.0.113.2"].label == "IPAddress"
    assert by_id["ip:10.1.1.1"].label == "IPAddress"
    # Admin-down reads down, never up.
    assert by_id["interface:srx-branch-01:ge-0/0/2.0"] \
        .props["status"] == "down"

    assert by_id["zone:srx-branch-01:trust"].label == "SecurityZone"
    allow = by_id["rule:srx-branch-01:trust-to-untrust:allow-web"]
    assert allow.props["action"] == "permit"
    assert "lan-net -> any" in allow.props["description"]
    assert "junos-https" in allow.props["description"]
    old = by_id["rule:srx-branch-01:trust-to-untrust:old-rule"]
    assert old.props["action"] == "deny"
    assert "[inactive]" in old.props["description"]

    nat = by_id["nat:srx-branch-01:source:trust-to-untrust:hide-lan"]
    assert nat.label == "NATRule"
    assert "FirewallRule" in nat.labels
    assert nat.props["sourceTranslation"] == "interface"
    dnat = by_id["nat:srx-branch-01:destination:inbound:web-dnat"]
    assert dnat.props["destinationTranslation"] == "web-pool"

    # Active SA -> up; absent from an answered SA list -> down.
    vpn_hq = by_id["link:srx-branch-01:vpn-hq"]
    assert vpn_hq.label == "VPNTunnel"
    assert vpn_hq.props["status"] == "up"
    assert "198.51.100.1" in vpn_hq.props["description"]
    vpn_dr = by_id["link:srx-branch-01:vpn-dr"]
    assert vpn_dr.props["status"] == "down"
    assert "no active SA" in vpn_dr.props["description"]

    route = by_id["route:srx-branch-01:0.0.0.0/0"]
    assert route.props["destination"] == "0.0.0.0/0"
    assert route.props["nextHop"] == "203.0.113.1"

    peer = by_id["bgp:srx-branch-01:10.255.0.1"]
    assert peer.props["asn"] == 65001
    assert peer.props["status"] == "up"
    assert "session state not pulled" in peer.props["description"]
    assert by_id["bgp:srx-branch-01:10.255.0.2"] \
        .props["status"] == "down"

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("IN_ZONE", "interface:srx-branch-01:ge-0/0/1.0",
            "zone:srx-branch-01:trust") in rels
    assert ("APPLIES_TO", "policy:srx-branch-01:security",
            "device:srx-branch-01") in rels
    assert ("ENFORCED_BY",
            "rule:srx-branch-01:trust-to-untrust:allow-web",
            "policy:srx-branch-01:security") in rels
    assert ("TERMINATES_AT", "link:srx-branch-01:vpn-hq",
            "device:srx-branch-01") in rels
    assert ("HAS_ROUTE", "device:srx-branch-01",
            "route:srx-branch-01:0.0.0.0/0") in rels
    assert ("HAS_BGP_SESSION", "device:srx-branch-01",
            "bgp:srx-branch-01:10.255.0.1") in rels
    assert all(n.props.get("discoverySource")
               == "Juniper SRX Junos REST API" for n in t.nodes)

    # Basic auth + JSON accept on every RPC; only read RPCs sent.
    assert all(auth == ("api-read", "secret")
               for _, auth, _, _ in session.calls)
    assert all(h["Accept"] == "application/json"
               for _, _, h, _ in session.calls)


def test_juniper_srx_sa_rpc_failure_is_tolerant():
    t = JuniperSRXConnector(
        _FakeSession(_payloads(), fail_sa=True)).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    vpn = by_id["link:srx-branch-01:vpn-hq"]
    # Unknown SA state reads degraded, never an invented up.
    assert vpn.props["status"] == "degraded"
    assert "SA state not available" in vpn.props["description"]


def test_juniper_srx_export_conforms():
    t = JuniperSRXConnector(
        _FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_juniper_srx_missing_credentials():
    try:
        JuniperSRXConnector().discover(Config())
    except ConnectorError as exc:
        assert "JUNIPER_SRX_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_juniper_srx_rejected_credentials():
    try:
        JuniperSRXConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
