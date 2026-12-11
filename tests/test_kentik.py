"""Kentik connector tests, against a fake V5 Admin + Query API.

Payloads use the vendor-documented shapes (device/site JSON from
the Kentik knowledge base; topXdata results rows keyed by
dimension name with Kentik-generated aggregates). No live Kentik
account was available — Kentik is paid/trial-only — so these pin
the tolerant parse, not a live capture.
"""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.kentik import KentikConnector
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
    """Routes by URL suffix; records (method, url, headers, body)."""

    def __init__(self, payloads, status=200, flow_status=None):
        self._payloads = payloads
        self._status = status
        self._flow_status = flow_status
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("GET", url, headers, None))
        if self._status != 200:
            return _FakeResponse({}, status=self._status)
        for suffix, payload in self._payloads.items():
            if url.endswith(suffix):
                return _FakeResponse(payload)
        return _FakeResponse({}, status=404)

    def post(self, url, headers=None, timeout=None, json=None):
        self.calls.append(("POST", url, headers, json))
        if self._status != 200:
            return _FakeResponse({}, status=self._status)
        if self._flow_status is not None:
            status, self._flow_status = self._flow_status, None
            return _FakeResponse({}, status=status)
        return _FakeResponse(self._payloads["topXdata"])


def _payloads():
    return {
        "/sites": {"sites": [
            {"id": 394, "site_name": "Ashburn", "site_type": "dc"},
        ]},
        "/devices": {"devices": [
            {"id": "9623", "device_name": "edge-ash-01",
             "device_subtype": "router", "site_id": 394,
             "device_flow_type": "netflow.v9",
             "device_sample_rate": "1024",
             "sending_ips": ["198.51.100.1"],
             "device_snmp_ip": "10.0.0.1",
             "device_description": "Ashburn edge"},
            {"id": "9624", "device_name": "host-01",
             "device_subtype": "host"},
        ]},
        "/device/9623/interfaces": {"interfaces": [
            {"id": 11, "interface_name": "xe-0/0/0",
             "interface_description": "Transit A",
             "interface_ip": "198.51.100.1/30",
             "interface_speed": 10000},
            {"id": 12, "interface_name": "xe-0/0/1"},
        ]},
        # host-01 interfaces deliberately absent (404 tolerated).
        "topXdata": {"results": [{"bucket": "Left +Y Axis",
                                  "data": [
            {"IP_src": "10.1.0.5", "IP_dst": "203.0.113.9",
             "AS_src": 65001, "AS_dst": 15169,
             "avg_bits_per_sec": 42000000.0,
             "max_bits_per_sec": 90000000.0,
             "sum_bytes": 18900000000,
             "sum_packets": 14000000,
             "key": "10.1.0.5"},
            {"IP_src": "10.1.0.6", "IP_dst": "10.2.0.7",
             "avg_bits_per_sec": 1000.0, "key": "10.1.0.6"},
            {"key": "junk-row-without-ips"},
        ]}]},
    }


def _config(**overrides):
    values = {"kentik_auth_email": "noc@example.com",
              "kentik_api_token": "test-token"}
    values.update(overrides)
    return Config(**values)


def _discover(session=None, **overrides):
    return KentikConnector(
        session=session or _FakeSession(_payloads())).discover(
            _config(**overrides))


def _nodes(t, label):
    return {n.id: n for n in t.nodes if label in n.all_labels()}


def _rels(t):
    return {(r.type, r.start_id, r.end_id) for r in t.rels}


def test_kentik_maps_sites_devices_interfaces():
    session = _FakeSession(_payloads())
    t = _discover(session)
    # Auth headers on every call; US base by default.
    assert all(h["X-CH-Auth-Email"] == "noc@example.com"
               for _, _, h, _ in session.calls)
    assert all(h["X-CH-Auth-API-Token"] == "test-token"
               for _, _, h, _ in session.calls)
    assert all(u.startswith("https://api.kentik.com/")
               for _, u, _, _ in session.calls)

    sites = _nodes(t, "Site")
    assert sites["site:kentik:394"].props["name"] == "Ashburn"

    devices = _nodes(t, "NetworkDevice")
    edge = devices["device:edge-ash-01"]
    assert "Router" in edge.all_labels()
    assert "sample rate 1024" in edge.props["description"]
    # Registration is not health: no invented status anywhere.
    assert all("status" not in n.props for n in t.nodes)
    rels = _rels(t)
    assert ("LOCATED_AT", "device:edge-ash-01",
            "site:kentik:394") in rels
    assert ("HAS_IP_ADDRESS", "device:edge-ash-01",
            "ip:198.51.100.1") in rels
    assert ("HAS_IP_ADDRESS", "device:edge-ash-01",
            "ip:10.0.0.1") in rels

    ifaces = _nodes(t, "Interface")
    xe = ifaces["interface:edge-ash-01:xe-0/0/0"]
    assert xe.props["speedMbps"] == 10000
    assert ("HAS_INTERFACE", "device:edge-ash-01",
            "interface:edge-ash-01:xe-0/0/0") in rels
    # CIDR suffix stripped to the bare address node.
    assert ("HAS_IP_ADDRESS", "interface:edge-ash-01:xe-0/0/0",
            "ip:198.51.100.1") in rels


def test_kentik_top_flows_become_flowrecords():
    session = _FakeSession(_payloads())
    t = _discover(session)
    flows = _nodes(t, "FlowRecord")
    assert set(flows) == {"flow:kentik:10.1.0.5->203.0.113.9",
                          "flow:kentik:10.1.0.6->10.2.0.7"}
    desc = flows["flow:kentik:10.1.0.5->203.0.113.9"].props[
        "description"]
    assert "avg 42,000,000 bits/s" in desc
    assert "18,900,000,000 bytes total" in desc
    assert "14,000,000 packets total" in desc
    assert "not health" in desc
    rels = _rels(t)
    assert ("CONNECTS_TO", "ip:10.1.0.5", "ip:203.0.113.9") in rels
    assert ("GENERATES", "flow:kentik:10.1.0.5->203.0.113.9",
            "metric:kentik:10.1.0.5->203.0.113.9") in rels
    ases = _nodes(t, "AutonomousSystem")
    assert ases["as:15169"].props["asn"] == 15169
    assert ("CONNECTS_TO", "as:65001", "as:15169") in rels

    # One bounded query: documented next-variant path first,
    # window/topx honoured, dimensions IP+AS both directions.
    posts = [c for c in session.calls if c[0] == "POST"]
    assert len(posts) == 1
    _, url, _, body = posts[0]
    assert url == ("https://api.kentik.com/api/next/v5/query/"
                   "topXdata")
    query = body["queries"][0]["query"]
    assert query["dimension"] == ["IP_src", "IP_dst",
                                  "AS_src", "AS_dst"]
    assert query["lookback_seconds"] == 3600
    assert query["topx"] == 25
    assert query["all_selected"] is True


def test_kentik_bounds_clamped_and_flow_404_fallback():
    session = _FakeSession(_payloads(), flow_status=404)
    t = _discover(session, kentik_top_flows=500,
                  kentik_flow_window_seconds=10)
    posts = [c for c in session.calls if c[0] == "POST"]
    # next-variant 404 -> plain v5 path retried once.
    assert [c[1] for c in posts] == [
        "https://api.kentik.com/api/next/v5/query/topXdata",
        "https://api.kentik.com/api/v5/query/topXdata"]
    query = posts[0][3]["queries"][0]["query"]
    assert query["topx"] == 40  # documented API maximum
    assert query["lookback_seconds"] == 60  # floor
    assert _nodes(t, "FlowRecord")


def test_kentik_auth_rate_limit_and_missing_env():
    with pytest.raises(ConnectorError, match="rejected"):
        _discover(_FakeSession(_payloads(), status=401))
    with pytest.raises(ConnectorError, match="rate limit"):
        _discover(_FakeSession(_payloads(), status=429))
    with pytest.raises(ConnectorError, match="KENTIK_AUTH_EMAIL"):
        KentikConnector(session=_FakeSession({})).discover(Config())


def test_kentik_export_conforms():
    t = _discover()
    g = export_topology(t)
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, _ = validate(g, shacl_graph=shapes)
    assert conforms
