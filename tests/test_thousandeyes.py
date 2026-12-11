"""ThousandEyes connector tests, against a fake API v7.

Payloads use the vendor-documented v7 shapes (agents/tests/
test-results/path-vis/alerts schemas from the Cisco DevNet
ThousandEyes API reference, read Dec 11, 2026). No live
ThousandEyes account was available — commercial SaaS — so these
pin the tolerant parse and the bounds, not a live capture.
"""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.thousandeyes import ThousandEyesConnector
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
    """Routes by URL suffix (query string ignored); records
    (method, url, headers, params)."""

    def __init__(self, payloads, status=200):
        self._payloads = payloads
        self._status = status
        self.calls = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append(("GET", url, headers, params))
        if self._status != 200:
            return _FakeResponse({}, status=self._status)
        path = url.split("?")[0]
        for suffix, payload in self._payloads.items():
            if path.endswith(suffix):
                return _FakeResponse(payload)
        return _FakeResponse({}, status=404)


def _payloads():
    return {
        "/agents": {"agents": [
            {"agentId": "11", "agentName": "ash-enterprise-01",
             "agentType": "enterprise",
             "location": "Ashburn, Virginia",
             "countryId": "US",
             "ipAddresses": ["10.0.0.5"],
             "publicIpAddresses": ["198.51.100.5"],
             "network": "Example ISP (AS 64500)"},
            {"agentId": "22", "agentName": "cloud-london",
             "agentType": "cloud", "location": "London",
             "countryId": "GB",
             "publicIpAddresses": ["203.0.113.22"]},
        ]},
        "/tests": {"tests": [
            {"testId": "1001", "testName": "Checkout API path",
             "type": "agent-to-server", "interval": 60,
             "enabled": True, "alertsEnabled": True,
             "server": "checkout.example.com:443"},
            {"testId": "1002", "testName": "Branch to DC",
             "type": "agent-to-agent", "interval": 300,
             "enabled": True, "targetAgentId": "22"},
            {"testId": "1003", "testName": "Old DNS check",
             "type": "dns-server", "interval": 600,
             "enabled": False, "domain": "example.com"},
        ]},
        "/test-results/1001/network": {"results": [
            # Older round for agent 11: must lose to the newer.
            {"agent": {"agentId": "11"}, "roundId": 1000,
             "date": "2026-12-11T17:00:00Z",
             "avgLatency": 90.0, "loss": 0.0,
             "sourceIp": "198.51.100.5",
             "serverIp": "203.0.113.9"},
            {"agent": {"agentId": "11"}, "roundId": 2000,
             "date": "2026-12-11T18:00:00Z",
             "avgLatency": 42.5, "minLatency": 40.0,
             "maxLatency": 55.0, "jitter": 1.2, "loss": 2.0,
             "sourceIp": "198.51.100.5",
             "serverIp": "203.0.113.9"},
            # 100% loss from London: link must read down.
            {"agent": {"agentId": "22"}, "roundId": 2000,
             "date": "2026-12-11T18:00:00Z", "loss": 100.0,
             "sourceIp": "203.0.113.22",
             "serverIp": "203.0.113.9"},
        ]},
        "/test-results/1001/path-vis": {"results": [
            {"agent": {"agentId": "11"}, "roundId": 2000,
             "date": "2026-12-11T18:00:00Z",
             "server": "checkout.example.com:443",
             "serverIp": "203.0.113.9",
             "sourceIp": "198.51.100.5",
             "pathTraces": [{"ipAddress": "203.0.113.9",
                             "numberOfHops": 3,
                             "pathId": "999",
                             "pathMtu": 1500,
                             "responseTime": 43}]},
        ]},
        "/test-results/1001/path-vis/11/2000": {"results": [
            {"agent": {"agentId": "11"}, "roundId": 2000,
             "serverIp": "203.0.113.9",
             "sourceIp": "198.51.100.5",
             "pathTraces": [
                 {"pathId": "999", "hops": [
                     {"hop": 1, "ipAddress": "198.51.100.1",
                      "prefix": "198.51.100.0/24",
                      "network": "Example ISP (AS 64500)",
                      "responseTime": 2,
                      "location": "Ashburn, Virginia"},
                     {"hop": 2, "ipAddress": "192.0.2.1",
                      "prefix": "192.0.2.0/24",
                      "rdns": "core1.example.net",
                      "network": "Transit Co (AS 64501)",
                      "responseTime": 20},
                     {"hop": 3, "ipAddress": "203.0.113.9",
                      "prefix": "203.0.113.0/24",
                      "network": "Hosting Co (AS 64502)",
                      "responseTime": 43},
                 ]},
             ]},
        ]},
        # Test 1002 results deliberately absent (404 tolerated).
        "/alerts/rules": {"rules": [
            {"ruleId": "127094", "ruleName": "Checkout loss"},
        ]},
        "/alerts": {"alerts": [
            {"id": "e9c3bf02-a48c-4aa8-9e5f-898800d6f569",
             "alertType": "end-to-end-server",
             "alertState": "trigger",
             "alertSeverity": "major",
             "alertRuleId": "127094",
             "startDate": "2026-12-11T17:58:00Z",
             "violationCount": 2, "suppressed": False,
             "_links": {"test": {"href":
                        "https://api.thousandeyes.com/v7/tests/"
                        "agent-to-server/1001"}}},
            {"id": "aaaa0000-0000-4000-8000-000000000000",
             "alertType": "http-server",
             "alertState": "clear",
             "alertSeverity": "minor",
             "alertRuleId": "127094",
             "_links": {"test": {"href":
                        "https://api.thousandeyes.com/v7/tests/"
                        "http-server/1001"}}},
        ]},
    }


def _config(**overrides):
    values = {"thousandeyes_api_token": "test-token"}
    values.update(overrides)
    return Config(**values)


def _discover(session=None, **overrides):
    session = session or _FakeSession(_payloads())
    topology = ThousandEyesConnector(
        session=session).discover(_config(**overrides))
    return topology, session


def _nodes(topology, label):
    return {n.id: n for n in topology.nodes if n.label == label}


def _rels(topology, rel_type):
    return {(r.start_id, r.end_id) for r in topology.rels
            if r.type == rel_type}


def test_thousandeyes_maps_agents_and_tests():
    topology, session = _discover()
    agents = _nodes(topology, "Server")
    assert set(agents) == {"server:thousandeyes:11",
                           "server:thousandeyes:22"}
    ash = agents["server:thousandeyes:11"]
    assert ash.props["hostname"] == "ash-enterprise-01"
    # Registration is not health: no invented status.
    assert "status" not in ash.props
    sites = _nodes(topology, "Site")
    assert "site:thousandeyes:ashburn-virginia" in sites
    assert ("server:thousandeyes:11",
            "site:thousandeyes:ashburn-virginia") in \
        _rels(topology, "LOCATED_AT")
    assert ("server:thousandeyes:11", "ip:198.51.100.5") in \
        _rels(topology, "HAS_IP_ADDRESS")
    assert ("server:thousandeyes:11", "ip:10.0.0.5") in \
        _rels(topology, "HAS_IP_ADDRESS")

    tests = _nodes(topology, "Trace")
    assert set(tests) == {"trace:thousandeyes:test:1001",
                          "trace:thousandeyes:test:1002",
                          "trace:thousandeyes:test:1003"}
    assert "status" not in tests[
        "trace:thousandeyes:test:1001"].props
    assert "disabled" in tests[
        "trace:thousandeyes:test:1003"].props["description"]
    endpoints = _nodes(topology, "ServiceEndpoint")
    assert "endpoint:thousandeyes:checkout.example.com" in \
        endpoints
    assert ("trace:thousandeyes:test:1001",
            "endpoint:thousandeyes:checkout.example.com") in \
        _rels(topology, "DEPENDS_ON")
    # Agent-to-agent target is the target agent's Server node.
    assert ("trace:thousandeyes:test:1002",
            "server:thousandeyes:22") in \
        _rels(topology, "DEPENDS_ON")
    # Bearer auth on every call; read-only GETs only.
    assert all(c[0] == "GET" for c in session.calls)
    assert all(c[2]["Authorization"] == "Bearer test-token"
               for c in session.calls)


def test_thousandeyes_measured_path_and_hops():
    topology, _ = _discover()
    links = _nodes(topology, "Link")
    e2e = links["link:thousandeyes:1001:11:203.0.113.9"]
    # Latest round wins; loss > 0 reads degraded, never up.
    assert e2e.props["status"] == "degraded"
    assert e2e.props["latencyMs"] == 42.5
    down = links["link:thousandeyes:1001:22:203.0.113.9"]
    assert down.props["status"] == "down"
    assert "latencyMs" not in down.props

    metrics = _nodes(topology, "Metric")
    net_metric = metrics["metric:thousandeyes:1001:11:network"]
    assert "loss 2%" in net_metric.props["description"]
    assert "jitter 1.2 ms" in net_metric.props["description"]
    assert ("link:thousandeyes:1001:11:203.0.113.9",
            "metric:thousandeyes:1001:11:network") in \
        _rels(topology, "GENERATES")

    paths = _nodes(topology, "NetworkPath")
    path_id = "path:thousandeyes:1001:11"
    assert path_id in paths
    assert ("trace:thousandeyes:test:1001", path_id) in \
        _rels(topology, "MEASURES")
    consists = _rels(topology, "CONSISTS_OF")
    assert (path_id, "link:thousandeyes:1001:11:203.0.113.9") \
        in consists
    # Hop links from path-vis detail, RTT on the far hop.
    hop_link = links[
        "link:thousandeyes:1001:11:198.51.100.1:192.0.2.1"]
    assert hop_link.props["status"] == "up"
    assert hop_link.props["latencyMs"] == 20.0
    assert (path_id,
            "link:thousandeyes:1001:11:192.0.2.1:203.0.113.9") \
        in consists
    # Hop IPs join IPAM/AS identity space.
    assert ("ip:192.0.2.1", "prefix:192.0.2.0/24") in \
        _rels(topology, "PART_OF")
    ases = _nodes(topology, "AutonomousSystem")
    assert ases["as:64501"].props["asn"] == 64501
    assert "prefix:203.0.113.0/24" in _nodes(topology, "IPPrefix")


def test_thousandeyes_alerts_active_only():
    topology, _ = _discover()
    alerts = _nodes(topology, "Alert")
    assert set(alerts) == {
        "alert:thousandeyes:e9c3bf02-a48c-4aa8-9e5f-898800d6f569"}
    alert = alerts[
        "alert:thousandeyes:e9c3bf02-a48c-4aa8-9e5f-898800d6f569"]
    assert alert.props["name"] == "Checkout loss"
    assert "severity major" in alert.props["description"]
    assert (alert.id, "trace:thousandeyes:test:1001") in \
        _rels(topology, "MONITORS")


def test_thousandeyes_bounds():
    # max_tests=0: no result calls at all.
    _, session = _discover(thousandeyes_max_tests=0)
    assert not any("/test-results/" in c[1]
                   for c in session.calls)
    # max_path_details=0: list calls happen, detail does not.
    topology, session = _discover(thousandeyes_max_path_details=0)
    assert any(c[1].endswith("/path-vis") for c in session.calls)
    assert not any("/path-vis/11/" in c[1]
                   for c in session.calls)
    assert not any(n.id.startswith("link:thousandeyes:1001:11:")
                   and n.id.count(":") > 4
                   for n in topology.nodes)
    # Window is passed through; bad window is a config error.
    _, session = _discover(thousandeyes_window="24h")
    assert any((c[3] or {}).get("window") == "24h"
               for c in session.calls)
    with pytest.raises(ConnectorError, match="THOUSANDEYES_WINDOW"):
        _discover(thousandeyes_window="yesterday")


def test_thousandeyes_auth_rate_limit_and_missing_env():
    with pytest.raises(ConnectorError,
                       match="THOUSANDEYES_API_TOKEN"):
        ThousandEyesConnector(
            session=_FakeSession({})).discover(Config())
    with pytest.raises(ConnectorError, match="rejected"):
        _discover(session=_FakeSession(_payloads(), status=401))
    with pytest.raises(ConnectorError, match="rate limit"):
        _discover(session=_FakeSession(_payloads(), status=429))


def test_thousandeyes_export_conforms():
    topology, _ = _discover()
    graph = export_topology(topology)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl",
                 format="turtle")
    conforms, _, _ = validate(graph, shacl_graph=shapes)
    assert conforms
