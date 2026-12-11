"""F5 BIG-IP connector tests: fake iControl REST transport, real shape."""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.f5 import F5Connector
from kg_builder.export import export_topology


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """Maps iControl REST paths to canned responses."""

    def __init__(self, login_status=200):
        self.headers = {}
        self.calls = []
        self.login_status = login_status

    def post(self, url, json=None, timeout=30, verify=True):
        self.calls.append(("POST", url, json))
        if self.login_status != 200:
            return FakeResponse({}, status=self.login_status)
        assert json["loginProviderName"] == "tmos"
        return FakeResponse({"token": {"token": "fake-token"}})

    def get(self, url, headers=None, timeout=30, verify=True):
        self.calls.append(("GET", url, headers or {}))
        assert (headers or {}).get("X-F5-Auth-Token") == "fake-token"
        if url.endswith("/mgmt/tm/sys/global-settings"):
            return FakeResponse({"hostname": "bigip01.example.com"})
        if url.endswith("/mgmt/tm/sys/version"):
            return FakeResponse({"entries": {
                "https://localhost/mgmt/tm/sys/version/0": {
                    "nestedStats": {"entries": {
                        "Version": {"description": "17.1.0"},
                        "Product": {"description": "BIG-IP"},
                    }}}}})
        if url.endswith("/mgmt/tm/ltm/node"):
            return FakeResponse({"items": [
                {"name": "web01", "partition": "Common",
                 "fullPath": "/Common/web01", "address": "10.1.0.11",
                 "state": "up", "session": "monitor-enabled"},
                {"name": "web02", "partition": "Common",
                 "fullPath": "/Common/web02", "address": "10.1.0.12",
                 "state": "checking", "session": "monitor-enabled"},
                {"name": "db01", "partition": "Common",
                 "fullPath": "/Common/db01", "address": "10.1.0.21",
                 "state": "up", "session": "user-disabled"},
            ]})
        if url.endswith("/mgmt/tm/ltm/pool"):
            return FakeResponse({"items": [
                {"name": "checkout_pool", "partition": "Common",
                 "fullPath": "/Common/checkout_pool",
                 "loadBalancingMode": "round-robin",
                 "monitor": "/Common/http"},
                {"name": "empty_pool", "partition": "Common",
                 "fullPath": "/Common/empty_pool",
                 "loadBalancingMode": "least-connections-member"},
            ]})
        if url.endswith("/mgmt/tm/ltm/pool/~Common~checkout_pool/members"):
            return FakeResponse({"items": [
                {"name": "web01:80", "partition": "Common",
                 "fullPath": "/Common/web01:80", "address": "10.1.0.11",
                 "state": "up", "session": "monitor-enabled"},
                # Named by address: must merge onto web02 by address.
                {"name": "10.1.0.12:80", "partition": "Common",
                 "fullPath": "/Common/10.1.0.12:80",
                 "address": "10.1.0.12",
                 "state": "checking", "session": "monitor-enabled"},
                {"name": "db01:5432", "partition": "Common",
                 "fullPath": "/Common/db01:5432", "address": "10.1.0.21",
                 "state": "up", "session": "user-disabled"},
            ]})
        if url.endswith("/mgmt/tm/ltm/pool/~Common~empty_pool/members"):
            return FakeResponse({"items": []})
        if url.endswith("/mgmt/tm/ltm/virtual"):
            return FakeResponse({"items": [
                {"name": "checkout_vs", "partition": "Common",
                 "fullPath": "/Common/checkout_vs",
                 "destination": "/Common/10.1.0.100:443",
                 "pool": "/Common/checkout_pool", "enabled": True,
                 "ipProtocol": "tcp",
                 "profilesReference": {"items": [
                     {"name": "http"}, {"name": "clientssl"}]}},
                {"name": "legacy_vs", "partition": "Common",
                 "fullPath": "/Common/legacy_vs",
                 "destination": "/Common/10.1.0.101:80",
                 "pool": "/Common/empty_pool", "disabled": True},
                {"name": "orphan_vs", "partition": "Common",
                 "fullPath": "/Common/orphan_vs",
                 "destination": "/Common/10.1.0.102:8443",
                 "pool": "/TenantA/hidden_pool", "enabled": True},
                {"name": "forwarding_vs", "partition": "Common",
                 "fullPath": "/Common/forwarding_vs",
                 "destination": "/Common/0.0.0.0:0", "enabled": True},
            ]})
        raise AssertionError(f"unexpected URL: {url}")


def _config(**overrides):
    cfg = Config(f5_url="https://bigip.example.com",
                 f5_username="ro-user", f5_password="secret")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_f5_builds_vip_pool_member_topology():
    session = FakeSession()
    topo = F5Connector(session=session).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}

    device = by_id["device:bigip01.example.com"]
    assert device.label == "LoadBalancer"
    assert device.props["firmwareVersion"] == "17.1.0"
    assert device.props["status"] == "up"

    # The edge: VIP -> pool -> members.
    vip = by_id["endpoint:Common/checkout_vs"]
    assert vip.label == "ServiceEndpoint"
    assert vip.props["ipAddressValue"] == "10.1.0.100"
    assert ("endpoint:Common/checkout_vs", "DEPENDS_ON",
            "pool:Common/checkout_pool") in rels
    assert ("endpoint:Common/checkout_vs", "DEPENDS_ON",
            "device:bigip01.example.com") in rels
    assert ("server:Common/web01", "MEMBER_OF",
            "pool:Common/checkout_pool") in rels
    # Address-named member merged onto the node-list server.
    assert "server:Common/10.1.0.12" not in by_id
    assert ("server:Common/web02", "MEMBER_OF",
            "pool:Common/checkout_pool") in rels
    assert ("interface:Common/web01:ltm", "HAS_IP_ADDRESS",
            "ip:10.1.0.11") in rels

    # Honest status: checking is degraded, never up; a disabled
    # session is down even though the monitor last saw up.
    assert by_id["server:Common/web01"].props["status"] == "up"
    assert by_id["server:Common/web02"].props["status"] == "degraded"
    assert by_id["server:Common/db01"].props["status"] == "down"
    # Pool: one up, one checking, one disabled -> degraded, and
    # the enabled VIP mirrors it.
    pool = by_id["pool:Common/checkout_pool"]
    assert pool.label == "ServerPool"
    assert pool.props["status"] == "degraded"
    assert "round-robin" in pool.props["description"]
    assert vip.props["status"] == "degraded"
    assert "clientssl" in vip.props["description"]

    # Empty pool is down; a disabled VIP is down whatever its pool.
    assert by_id["pool:Common/empty_pool"].props["status"] == "down"
    assert by_id["endpoint:Common/legacy_vs"].props["status"] == "down"

    # Pool referenced but not listed: stub with no invented status,
    # and its VIP carries none either.
    stub = by_id["pool:TenantA/hidden_pool"]
    assert "status" not in stub.props
    assert "status" not in by_id["endpoint:Common/orphan_vs"].props
    # Enabled VIP with no pool: no invented "up".
    assert "status" not in by_id["endpoint:Common/forwarding_vs"].props

    for node in topo.nodes:
        assert node.props["discoverySource"] == "F5 iControl REST"
        assert node.props["confidence"] == 0.95
        assert node.props["lastSeen"]
    # Login POST first, then read-only GETs only.
    assert session.calls[0][0] == "POST"
    assert all(c[0] == "GET" for c in session.calls[1:])


def test_f5_export_conforms_to_shacl():
    topo = F5Connector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_f5_needs_credentials():
    with pytest.raises(ConnectorError, match="F5_URL"):
        F5Connector(session=FakeSession()).discover(Config())


def test_f5_rejected_credentials():
    with pytest.raises(ConnectorError, match="401"):
        F5Connector(session=FakeSession(login_status=401)).discover(
            _config())
