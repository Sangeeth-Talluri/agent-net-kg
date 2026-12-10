"""Palo Alto PAN-OS connector tests, against a fake REST + XML API."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.panos import PANOSConnector
from kg_builder.export import export_topology

_SYSTEM_XML = """<response status="success"><result><system>
<hostname>pa-440-01</hostname><serial>0123456789</serial>
<model>PA-440</model><sw-version>11.1.2</sw-version>
<ip-address>10.0.0.1</ip-address>
</system></result></response>"""


class _FakeResponse:
    def __init__(self, payload=None, text="", status=200):
        self._payload = payload
        self.text = text
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeSession:
    """Fake PAN-OS API: REST path suffix -> JSON payload, XML op -> XML."""

    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status

    def get(self, url, headers=None, params=None, timeout=None):
        if params and params.get("type") == "op":
            return _FakeResponse(text=_SYSTEM_XML, status=self._status)
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)


def _wrapped(entries):
    return {"response": {"@status": "success",
                         "result": {"entry": entries}}}


def _payloads():
    return {
        "/Network/EthernetInterfaces": _wrapped([
            {"@name": "ethernet1/1", "link-state": "up",
             "ip": {"entry": [{"@name": "10.0.0.1/24"}]}, "tag": "10"},
            {"@name": "ethernet1/2", "link-state": "down"},
        ]),
        "/Network/Zones": _wrapped([
            {"@name": "trust",
             "network": {"layer3": {"member": ["ethernet1/1"]}}},
            {"@name": "untrust",
             "network": {"layer3": {"member": ["ethernet1/2"]}},
             "zone-protection-profile": "strict"},
        ]),
        "/Policies/SecurityRules": _wrapped([
            {"@name": "allow-web",
             "from": {"member": ["trust"]},
             "to": {"member": ["untrust"]},
             "source": {"member": ["10.0.0.0/24"]},
             "destination": {"member": ["any"]},
             "application": {"member": ["web-browsing"]},
             "service": {"member": ["service-http"]},
             "action": "allow", "description": "Allow web out"},
            {"@name": "deny-all",
             "from": {"member": ["any"]}, "to": {"member": ["any"]},
             "source": {"member": ["any"]},
             "destination": {"member": ["any"]},
             "action": "deny", "description": "Default deny"},
        ]),
        "/Policies/NATRules": _wrapped([
            {"@name": "outbound-nat",
             "from": {"member": ["trust"]},
             "to": {"member": ["untrust"]},
             "source-translation": {
                 "dynamic-ip-and-port": {
                     "translated-address": {
                         "member": ["203.0.113.10"]}}},
             "destination-translation": {
                 "translated-address": "10.1.0.5",
                 "translated-port": "8080"}},
        ]),
        # Bare list, not the response/result wrap: the parser must
        # tolerate both shapes.
        "/Network/IPSecTunnels": [
            {"@name": "tunnel-dc", "peer-address": "198.51.100.1",
             "ike-gateway": "gw-dc"},
        ],
    }


def _config():
    return Config(panos_url="https://pa-440-01.example",
                  panos_api_key="key", panos_vsys="vsys1")


def test_panos_maps_firewall_interfaces_zones_rules_nat_tunnel():
    t = PANOSConnector(_FakeSession(_payloads())).discover(_config())
    by_id = {n.id: n for n in t.nodes}
    fw = by_id["device:pa-440-01"]
    assert fw.label == "Firewall"
    assert "NetworkDevice" in fw.labels
    assert fw.props["hostname"] == "pa-440-01"
    assert fw.props["model"] == "PA-440"
    assert fw.props["serialNumber"] == "0123456789"
    assert fw.props["firmwareVersion"] == "11.1.2"
    assert fw.props["status"] == "up"

    assert by_id["interface:pa-440-01:ethernet1/1"].props["status"] == "up"
    assert by_id["interface:pa-440-01:ethernet1/1"].props[
        "description"] == "VLAN 10"
    assert by_id["interface:pa-440-01:ethernet1/2"].props["status"] \
        == "down"
    assert by_id["ip:10.0.0.1"].label == "IPAddress"
    assert by_id["ip:10.0.0.1"].props["ipAddressValue"] == "10.0.0.1"

    assert by_id["zone:pa-440-01:trust"].label == "SecurityZone"
    assert by_id["zone:pa-440-01:untrust"].props["description"] == (
        "zone-protection-profile: strict")

    assert by_id["policy:pa-440-01:vsys1"].label == "FirewallPolicy"
    allow = by_id["rule:pa-440-01:allow-web"]
    assert allow.props["action"] == "allow"
    assert "trust -> untrust" in allow.props["description"]
    assert "web-browsing" in allow.props["description"]
    assert by_id["rule:pa-440-01:deny-all"].props["action"] == "deny"

    nat = by_id["nat:pa-440-01:outbound-nat"]
    assert nat.label == "NATRule"
    assert "FirewallRule" in nat.labels
    assert nat.props["action"] == "nat"
    assert nat.props["sourceTranslation"] == (
        "dynamic-ip-and-port: 203.0.113.10")
    assert "10.1.0.5" in nat.props["destinationTranslation"]
    assert "8080" in nat.props["destinationTranslation"]

    tunnel = by_id["link:pa-440-01:tunnel-dc"]
    assert tunnel.label == "VPNTunnel"
    assert "Link" in tunnel.labels
    assert "198.51.100.1" in tunnel.props["description"]

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:pa-440-01",
            "interface:pa-440-01:ethernet1/1") in rels
    assert ("HAS_IP_ADDRESS", "interface:pa-440-01:ethernet1/1",
            "ip:10.0.0.1") in rels
    assert ("IN_ZONE", "interface:pa-440-01:ethernet1/1",
            "zone:pa-440-01:trust") in rels
    assert ("IN_ZONE", "interface:pa-440-01:ethernet1/2",
            "zone:pa-440-01:untrust") in rels
    assert ("APPLIES_TO", "policy:pa-440-01:vsys1",
            "device:pa-440-01") in rels
    assert ("ENFORCED_BY", "rule:pa-440-01:allow-web",
            "policy:pa-440-01:vsys1") in rels
    assert ("ENFORCED_BY", "nat:pa-440-01:outbound-nat",
            "policy:pa-440-01:vsys1") in rels
    assert ("TERMINATES_AT", "link:pa-440-01:tunnel-dc",
            "device:pa-440-01") in rels
    assert all(n.props.get("discoverySource") == "PAN-OS API"
               for n in t.nodes)


def test_panos_export_conforms():
    t = PANOSConnector(_FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_panos_missing_credentials():
    try:
        PANOSConnector().discover(Config())
    except ConnectorError as exc:
        assert "PANOS_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_panos_rejected_key():
    try:
        PANOSConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
