"""Infoblox connector tests: fake WAPI transport, real topology shape."""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.infoblox import InfobloxConnector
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
    """Maps WAPI object types to paged responses."""

    def __init__(self, status=200):
        self.headers = {}
        self.calls = []
        self.status = status

    def get(self, url, params=None, timeout=30, verify=True):
        self.calls.append((url, params or {}))
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        params = params or {}
        if params.get("_page_id") == "page2":
            return FakeResponse({"result": [
                {"network": "10.2.0.0/16", "network_view": "default"},
            ]})
        if url.endswith("/network"):
            return FakeResponse({"result": [
                {"network": "10.1.0.0/16", "network_view": "default",
                 "comment": "HQ"},
            ], "next_page_id": "page2"})
        if url.endswith("/ipv4address"):
            assert params.get("status") == "USED"
            return FakeResponse({"result": [
                {"ip_address": "10.1.0.10", "network": "10.1.0.0/16",
                 "names": ["checkout.example.com"],
                 "mac_address": "aa:bb:cc:11:22:33", "status": "USED",
                 "lease_state": "ACTIVE", "is_conflict": False},
                {"ip_address": "10.1.0.11", "network": "10.1.0.0/16",
                 "names": [], "status": "UNUSED"},
                {"ip_address": "10.9.0.5", "network": "10.9.0.0/16",
                 "names": ["orphan.example.com"], "status": "USED",
                 "is_conflict": True},
            ]})
        if url.endswith("/record:host"):
            return FakeResponse({"result": [
                {"name": "checkout.example.com", "view": "default",
                 "ipv4addrs": [{"ipv4addr": "10.1.0.10"}],
                 "ipv6addrs": [{"ipv6addr": "fd00::10"}]},
            ]})
        raise AssertionError(f"unexpected URL: {url}")


def _config(**overrides):
    cfg = Config(infoblox_url="https://gridmaster.example.com",
                 infoblox_username="ro-user",
                 infoblox_password="secret")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_infoblox_builds_topology():
    session = FakeSession()
    topo = InfobloxConnector(session=session).discover(_config())
    ids = topo.node_ids()
    by_id = {n.id: n for n in topo.nodes}
    # Paging followed; prefix ids match the NetBox convention.
    assert "prefix:10.1.0.0/16" in ids and "prefix:10.2.0.0/16" in ids
    assert by_id["prefix:10.1.0.0/16"].label == "IPPrefix"
    assert by_id["prefix:10.1.0.0/16"].props["description"] == "HQ"
    # USED only — unused space never enters the graph.
    assert "ip:10.1.0.10" in ids and "ip:10.1.0.11" not in ids
    assert by_id["ip:10.1.0.10"].props["name"] == "checkout.example.com"
    assert by_id["ip:10.1.0.10"].props["leaseState"] == "ACTIVE"
    assert "conflict" in by_id["ip:10.9.0.5"].props["description"]
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert ("ip:10.1.0.10", "PART_OF", "prefix:10.1.0.0/16") in rels
    # Address in an unknown network gets no invented prefix link.
    assert not any(r[0] == "ip:10.9.0.5" for r in rels)
    # Host record resolves to the same IP node as the address list.
    assert by_id["server:checkout.example.com"].label == "Server"
    assert ("server:checkout.example.com", "HAS_INTERFACE",
            "interface:checkout.example.com:host") in rels
    assert ("interface:checkout.example.com:host", "HAS_IP_ADDRESS",
            "ip:10.1.0.10") in rels
    assert ("interface:checkout.example.com:host", "HAS_IP_ADDRESS",
            "ip:fd00::10") in rels
    for node in topo.nodes:
        assert node.props["discoverySource"] == "Infoblox WAPI"
        assert node.props["confidence"] == 0.9
        assert node.props["lastSeen"]
    # WAPI version in the path, read-only GETs only.
    assert all("/wapi/v2.12/" in url for url, _ in session.calls)


def test_infoblox_network_view_filter():
    session = FakeSession()
    InfobloxConnector(session=session).discover(
        _config(infoblox_network_view="corp"))
    filtered = [p for url, p in session.calls
                if url.endswith(("/network", "/ipv4address"))
                and "_page_id" not in p]
    assert filtered and all(p.get("network_view") == "corp"
                            for p in filtered)


def test_infoblox_export_conforms_to_shacl():
    topo = InfobloxConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_infoblox_needs_credentials():
    with pytest.raises(ConnectorError, match="INFOBLOX_URL"):
        InfobloxConnector(session=FakeSession()).discover(Config())


def test_infoblox_rejected_credentials():
    with pytest.raises(ConnectorError, match="401"):
        InfobloxConnector(session=FakeSession(status=401)).discover(
            _config())
