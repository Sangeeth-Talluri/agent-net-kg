"""Oxidized connector tests: fake transport, real shape."""

from urllib.parse import unquote, urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.oxidized import OxidizedConnector
from kg_builder.export import export_topology

NODES = [
    {"name": "core1", "full_name": "dc1/core1", "group": "dc1",
     "ip": "10.0.0.1", "model": "iosxr",
     "last": {"start": "2026-12-11 13:59:55 UTC",
              "end": "2026-12-11 14:00:00 UTC",
              "status": "success", "time": 5.25},
     # vars often hold device credentials: never read.
     "vars": {"username": "admin", "password": "s3cret-value",
              "enable": "enable-secret"}},
    {"name": "fw1", "full_name": "dc1/fw1", "group": "dc1",
     "ip": "fw1.example.com", "model": "panos",
     "last": {"start": "2026-12-11 14:05:00 UTC",
              "end": "2026-12-11 14:05:30 UTC",
              "status": "no_connection", "time": 30.0},
     "vars": None},
    # ios spans routers and switches: stays plain NetworkDevice.
    # Never backed up: no last run at all.
    {"name": "sw1", "full_name": "branch/sw1", "group": "branch",
     "ip": "10.0.0.3", "model": "ios", "status": "never",
     "last": None, "vars": None},
    # Same name in two groups: ids must not collide.
    {"name": "edge1", "full_name": "a/edge1", "group": "a",
     "ip": "10.1.0.1", "model": "vyos",
     "last": {"end": "2026-12-11 12:00:00 UTC",
              "status": "success", "time": 2.0}},
    {"name": "edge1", "full_name": "b/edge1", "group": "b",
     "ip": "10.1.0.2", "model": "ios",
     "last": {"end": "2026-12-11 12:30:00 UTC",
              "status": "success", "time": 2.5}},
]

VERSIONS = {
    "dc1/core1": [
        {"oid": "abc123def456", "date": "2026-12-10 09:15:00 UTC",
         "author": {"name": "alice", "email": "alice@example.com"},
         "message": "update from alice via syslog"},
        {"oid": "111222333444", "date": "2026-12-01T08:00:00Z",
         "author": "oxidized", "message": ""},
    ],
    "branch/sw1": [],
    "a/edge1": [{"oid": "aaaabbbbcccc",
                 "date": "2026-12-09 10:00:00 UTC",
                 "author": "bob", "message": "manual"}],
    "b/edge1": [],
    # dc1/fw1 deliberately absent: version endpoint 500s
    # (file-output install / no history) and must be tolerated.
}


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, nodes_status=200, nodes_payload=None):
        self.calls = []
        self.nodes_status = nodes_status
        self.nodes_payload = NODES if nodes_payload is None \
            else nodes_payload

    def get(self, url, auth=None, headers=None, timeout=30,
            verify=True):
        path = unquote(urlparse(url).path)
        self.calls.append((path, auth))
        # Config text and mutating endpoints are never touched.
        assert "/node/fetch" not in path
        assert "/node/next" not in path
        assert "/reload" not in path
        if path == "/nodes.json":
            return FakeResponse(self.nodes_payload,
                                status=self.nodes_status)
        if path.startswith("/node/version/") \
                and path.endswith(".json"):
            full_name = path[len("/node/version/"):-len(".json")]
            if full_name not in VERSIONS:
                return FakeResponse(status=500)
            return FakeResponse(VERSIONS[full_name])
        raise AssertionError(f"unexpected GET {url}")


def _config(**overrides):
    cfg = Config(oxidized_url="http://oxidized.example.com:8888")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_oxidized_builds_devices_groups_and_versions():
    session = FakeSession()
    topo = OxidizedConnector(session=session).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert len(by_id) == len(topo.nodes)  # no duplicate nodes

    # Model -> role only where unambiguous.
    core = by_id["device:core1"]
    assert core.label == "Router"
    assert "NetworkDevice" in core.all_labels()
    assert core.props["model"] == "iosxr"
    assert by_id["device:fw1"].label == "Firewall"
    assert by_id["device:sw1"].label == "NetworkDevice"

    # Groups are Site nodes; devices LOCATED_AT them.
    assert by_id["site:oxidized/dc1"].props["name"] == "dc1"
    assert ("device:core1", "LOCATED_AT",
            "site:oxidized/dc1") in rels
    assert ("device:sw1", "LOCATED_AT",
            "site:oxidized/branch") in rels

    # Management IP literal -> Interface + IPAddress (ip: merges).
    assert ("device:core1", "HAS_INTERFACE",
            "interface:core1:oxidized") in rels
    assert ("interface:core1:oxidized", "HAS_IP_ADDRESS",
            "ip:10.0.0.1") in rels
    # DNS management address: described, not minted as an IP.
    assert "fw1.example.com (DNS)" in \
        by_id["device:fw1"].props["description"]
    assert not any(n.id.startswith("ip:fw1") for n in topo.nodes)

    # Duplicate names across groups get source-scoped ids.
    assert "device:oxidized/a/edge1" in by_id
    assert "device:oxidized/b/edge1" in by_id
    assert "device:edge1" not in by_id

    # Backup outcome is described, never device status: a
    # successful backup is not "up", no_connection is not "down".
    assert all("status" not in n.props for n in topo.nodes)
    assert "last backup success" in core.props["description"]
    assert "2026-12-11T14:00:00+00:00" in core.props["description"]
    assert "last backup no_connection" in \
        by_id["device:fw1"].props["description"]
    assert "never backed up" in by_id["device:sw1"].props[
        "description"]

    # Version history -> ChangeEvents with metadata only.
    change = by_id["change:oxidized/dc1/core1/abc123def456"]
    assert change.label == "ChangeEvent"
    assert change.props["lastSeen"] == "2026-12-10T09:15:00+00:00"
    assert "author alice" in change.props["description"]
    assert "update from alice" in change.props["description"]
    assert (change.id, "APPLIES_TO", "device:core1") in rels
    assert "change:oxidized/dc1/core1/111222333444" in by_id
    assert ("change:oxidized/a/edge1/aaaabbbbcccc", "APPLIES_TO",
            "device:oxidized/a/edge1") in rels
    # fw1's version endpoint 500ed: device kept, no changes.
    assert not any(n.id.startswith("change:oxidized/dc1/fw1")
                   for n in topo.nodes)

    # Node vars (credentials) never enter the graph.
    blob = repr([n.props for n in topo.nodes])
    assert "s3cret-value" not in blob
    assert "enable-secret" not in blob
    assert "admin" not in blob


def test_oxidized_version_limit_bounds_and_disables():
    session = FakeSession()
    topo = OxidizedConnector(session=session).discover(
        _config(oxidized_version_limit=1))
    changes = [n for n in topo.nodes if n.label == "ChangeEvent"]
    # core1 capped at its newest version; a/edge1 has one.
    assert len(changes) == 2

    session = FakeSession()
    topo = OxidizedConnector(session=session).discover(
        _config(oxidized_version_limit=0))
    assert not any(n.label == "ChangeEvent" for n in topo.nodes)
    assert all("/node/version/" not in path
               for path, _ in session.calls)


def test_oxidized_reverse_proxy_basic_auth():
    session = FakeSession()
    OxidizedConnector(session=session).discover(_config(
        oxidized_username="reader",
        oxidized_password="proxy-pass"))
    assert session.calls
    assert all(auth == ("reader", "proxy-pass")
               for _, auth in session.calls)


def test_oxidized_export_conforms_to_shacl():
    topo = OxidizedConnector(session=FakeSession()).discover(
        _config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_oxidized_needs_url():
    with pytest.raises(ConnectorError, match="OXIDIZED_URL"):
        OxidizedConnector(session=FakeSession()).discover(Config())


def test_oxidized_proxy_rejection_is_clear():
    with pytest.raises(ConnectorError, match="reverse proxy"):
        OxidizedConnector(
            session=FakeSession(nodes_status=401)).discover(
                _config())


def test_oxidized_non_list_nodes_is_clear():
    with pytest.raises(ConnectorError, match="did not return a list"):
        OxidizedConnector(
            session=FakeSession(nodes_payload={"oops": 1})
        ).discover(_config())
