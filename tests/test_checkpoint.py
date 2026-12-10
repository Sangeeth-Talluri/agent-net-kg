"""Check Point Management API connector tests, against a fake
Management API."""

import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.checkpoint import CheckPointConnector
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
    """Fake Management API: command suffix -> JSON payload. Records
    whether logout was called, so the test proves the session is
    always closed."""

    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status
        self.logged_out = False
        self.seen_sids = set()

    def post(self, url, headers=None, json=None, timeout=None):
        if headers and headers.get("X-chkp-sid"):
            self.seen_sids.add(headers["X-chkp-sid"])
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                if suffix == "/web_api/logout":
                    self.logged_out = True
                return _FakeResponse(payload, self._status)
        return _FakeResponse({}, status=404)


def _payloads():
    return {
        "/web_api/login": {"sid": "fake-sid"},
        "/web_api/logout": {},
        "/web_api/show-packages": {
            "objects": [
                {"name": "Standard", "access": True,
                 "threat-prevention": True},
                {"name": "NoAccess", "access": False},
            ],
            "from": 1, "to": 2, "total": 2},
        "/web_api/show-gateways-and-servers": {
            "objects": [
                {"name": "cp-gw-01", "type": "simple-gateway",
                 "ipv4-address": "10.0.0.5", "version": "R81.20",
                 "hardware": "Quantum 6200",
                 "interfaces": [
                     {"interface-name": "eth0",
                      "ipv4-address": "10.0.0.5", "topology": "internal"},
                     {"interface-name": "eth1",
                      "ipv4-address": "203.0.113.1",
                      "topology": "external"},
                 ]},
                {"name": "cp-gw-02", "type": "cluster-member",
                 "ipv4-address": "10.0.0.6", "version": "R81.20",
                 "interfaces": [
                     {"interface-name": "eth0",
                      "ipv4-address": "10.0.0.6"},
                 ]},
                # Cluster container and management host: skipped.
                {"name": "cp-cluster", "type": "CpmiGatewayCluster",
                 "ipv4-address": "10.0.0.7", "interfaces": []},
                {"name": "cp-mgmt", "type": "checkpoint-host",
                 "ipv4-address": "10.0.0.1", "interfaces": []},
            ],
            "from": 1, "to": 4, "total": 4},
        "/web_api/show-access-rulebase": {
            "from": 1, "to": 2, "total": 2, "name": "Network",
            "rulebase": [
                {"type": "section", "name": "Section1",
                 "rulebase": [
                     {"type": "rule", "rule-number": 1,
                      "name": "allow-web",
                      "enabled": True,
                      "source": [{"name": "Internal_Net"}],
                      "destination": [{"name": "Any"}],
                      "service": [{"name": "https"}],
                      "action": {"name": "Accept"},
                      "track": {"name": "Log"},
                      "install-on": [{"name": "Policy Targets"}],
                      "comments": "web out"},
                 ]},
                {"type": "rule", "rule-number": 2, "name": "cleanup",
                 "enabled": False,
                 "source": [{"name": "Any"}],
                 "destination": [{"name": "Any"}],
                 "service": [{"name": "Any"}],
                 "action": {"name": "Drop"},
                 "track": {"name": "None"},
                 "comments": ""},
            ]},
        "/web_api/show-nat-rulebase": {
            "from": 1, "to": 2, "total": 2,
            "rulebase": [
                {"type": "rule", "rule-number": 1,
                 "name": "hide-lan", "enabled": True,
                 "original-source": {"name": "Internal_Net"},
                 "original-destination": {"name": "Any"},
                 "original-service": {"name": "Any"},
                 "translated-source": {"name": "203.0.113.1"},
                 "translated-destination": {"name": "Original"},
                 "translated-service": {"name": "Original"},
                 "method": "hide",
                 "comments": "hide behind the external IP"},
                # Auto-generated NAT is derived, not policy: skipped.
                {"type": "rule", "rule-number": 2,
                 "name": "auto-nat", "enabled": True,
                 "auto-generated": True,
                 "original-source": {"name": "Any"},
                 "original-destination": {"name": "Any"},
                 "original-service": {"name": "Any"},
                 "translated-source": {"name": "Original"},
                 "translated-destination": {"name": "Original"},
                 "translated-service": {"name": "Original"}},
            ]},
        "/web_api/show-vpn-communities-star": {
            "objects": [
                {"name": "hub-spoke",
                 "center-gateways": [{"name": "cp-gw-01"}],
                 "satellite-gateways": [{"name": "cp-gw-02"}]},
            ],
            "from": 1, "to": 1, "total": 1},
        "/web_api/show-vpn-communities-meshed": {
            "objects": [], "from": 1, "to": 0, "total": 0},
    }


def _config():
    return Config(checkpoint_url="https://cp-mgmt.example",
                  checkpoint_user="api-read",
                  checkpoint_password="secret")


def test_checkpoint_maps_gateways_interfaces_rules_nat_vpn():
    session = _FakeSession(_payloads())
    t = CheckPointConnector(session).discover(_config())
    by_id = {n.id: n for n in t.nodes}

    gw1 = by_id["device:cp-gw-01"]
    assert gw1.label == "Firewall"
    assert "NetworkDevice" in gw1.labels
    assert gw1.props["hostname"] == "cp-gw-01"
    assert gw1.props["model"] == "Quantum 6200"
    assert gw1.props["firmwareVersion"] == "R81.20"
    assert "10.0.0.5" in gw1.props["description"]
    assert by_id["device:cp-gw-02"].props["hostname"] == "cp-gw-02"
    # Cluster container and management host are not devices.
    assert "device:cp-cluster" not in by_id
    assert "device:cp-mgmt" not in by_id

    # Interfaces use interface-name, not name; no invented status.
    eth0 = by_id["interface:cp-gw-01:eth0"]
    assert "status" not in eth0.props
    assert eth0.props["description"] == "topology: internal"
    assert by_id["ip:10.0.0.5"].label == "IPAddress"
    assert by_id["ip:203.0.113.1"].label == "IPAddress"

    # Package with access:true wins; the rulebase layer is Network.
    assert by_id["policy:Standard"].label == "FirewallPolicy"
    assert "policy:NoAccess" not in by_id

    allow = by_id["rule:Standard:1"]
    assert allow.props["action"] == "accept"
    assert allow.props["name"] == "allow-web"
    assert "Internal_Net -> Any" in allow.props["description"]
    assert "service: https" in allow.props["description"]
    assert "track: Log" in allow.props["description"]
    assert "web out" in allow.props["description"]
    deny = by_id["rule:Standard:2"]
    assert deny.props["action"] == "drop"
    assert "[disabled]" in deny.props["description"]

    nat = by_id["nat-rule:Standard:1"]
    assert nat.label == "NATRule"
    assert "FirewallRule" in nat.labels
    assert nat.props["action"] == "nat"
    assert "Internal_Net" in nat.props["description"]
    assert "203.0.113.1" in nat.props["description"]
    assert "method: hide" in nat.props["description"]
    assert "nat-rule:Standard:2" not in by_id  # auto-generated

    tunnel = by_id["link:hub-spoke"]
    assert tunnel.label == "VPNTunnel"
    assert "Link" in tunnel.labels
    assert tunnel.props["status"] == "up"
    assert "cp-gw-01" in tunnel.props["description"]
    assert "cp-gw-02" in tunnel.props["description"]

    rels = {(r.type, r.start_id, r.end_id) for r in t.rels}
    assert ("HAS_INTERFACE", "device:cp-gw-01",
            "interface:cp-gw-01:eth0") in rels
    assert ("HAS_IP_ADDRESS", "interface:cp-gw-01:eth0",
            "ip:10.0.0.5") in rels
    assert ("APPLIES_TO", "policy:Standard",
            "device:cp-gw-01") in rels
    assert ("ENFORCED_BY", "rule:Standard:1",
            "policy:Standard") in rels
    assert ("ENFORCED_BY", "nat-rule:Standard:1",
            "policy:Standard") in rels
    assert ("TERMINATES_AT", "link:hub-spoke",
            "device:cp-gw-01") in rels
    assert ("TERMINATES_AT", "link:hub-spoke",
            "device:cp-gw-02") in rels
    assert all(n.props.get("discoverySource")
               == "Check Point Management API" for n in t.nodes)

    # The session id was sent, and logout ran even on success.
    assert session.seen_sids == {"fake-sid"}
    assert session.logged_out


def test_checkpoint_export_conforms():
    t = CheckPointConnector(
        _FakeSession(_payloads())).discover(_config())
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms


def test_checkpoint_missing_credentials():
    try:
        CheckPointConnector().discover(Config())
    except ConnectorError as exc:
        assert "CHECKPOINT_URL" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")


def test_checkpoint_rejected_credentials():
    try:
        CheckPointConnector(
            _FakeSession(_payloads(), status=401)).discover(_config())
    except ConnectorError as exc:
        assert "rejected" in str(exc)
    else:  # pragma: no cover - the connector must raise
        raise AssertionError("expected ConnectorError")
