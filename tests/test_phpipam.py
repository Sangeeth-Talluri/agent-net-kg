"""phpIPAM connector tests: fake REST transport, real topology shape."""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.phpipam import PhpIPAMConnector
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


def _ok(data):
    return FakeResponse({"code": 200, "success": True, "data": data})


class FakeSession:
    """Maps phpIPAM controllers to envelope responses.

    ``legacy=True`` simulates phpIPAM < 1.5: no addresses/all/, and
    the plural vlans//vrfs/ controller spellings.
    """

    def __init__(self, status=200, legacy=False):
        self.headers = {}
        self.calls = []
        self.posts = []
        self.status = status
        self.legacy = legacy

    def post(self, url, auth=None, headers=None, timeout=30,
             verify=True):
        self.posts.append((url, auth))
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        assert url.endswith("/api/kgapp/user/")
        return _ok({"token": "session-token",
                    "expires": "2026-12-12 00:00:00"})

    def get(self, url, headers=None, timeout=30, verify=True):
        self.calls.append((url, headers or {}))
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        if url.endswith("/sections/"):
            return _ok([
                {"id": "1", "name": "Customers",
                 "description": "Customer networks",
                 "masterSection": "0"},
                {"id": "2", "name": "HQ", "masterSection": "1"},
            ])
        if url.endswith(("/vlan/", "/vlans/")):
            if self.legacy and url.endswith("/vlan/"):
                return FakeResponse({}, status=404)
            return _ok([{"id": "5", "domainId": "1", "name": "servers",
                         "number": "10",
                         "description": "Server VLAN"}])
        if url.endswith(("/vrf/", "/vrfs/")):
            if self.legacy and url.endswith("/vrf/"):
                return FakeResponse({}, status=404)
            return _ok([{"id": "3", "name": "corp", "rd": "65000:1",
                         "description": "Corporate", "sections": "1;2"}])
        if url.endswith("/devices/"):
            return _ok([{
                "id": "7", "hostname": "core-sw-01",
                "ip_addr": "10.1.0.2", "type": "Switch",
                "description": "HQ core", "sections": "2",
                "snmp_community": "must-not-leak",
                "snmp_v3_auth_pass": "must-not-leak-either",
            }])
        if url.endswith("/subnets/"):
            return _ok([
                {"id": "10", "subnet": "10.1.0.0", "mask": "16",
                 "sectionId": "2", "description": "HQ supernet",
                 "vlanId": "0", "vrfId": "3", "masterSubnetId": "0",
                 "isFolder": "0"},
                {"id": "11", "subnet": "10.1.1.0", "mask": "24",
                 "sectionId": "2", "description": "Servers",
                 "vlanId": "5", "vrfId": "3", "masterSubnetId": "10",
                 "isFolder": "0", "isFull": "1"},
                {"id": "12", "subnet": "0.0.0.0", "mask": "0",
                 "sectionId": "2", "description": "Folder",
                 "isFolder": "1"},
                {"id": "13", "subnet": "2001:0db8:0001:0000::",
                 "mask": "64", "sectionId": "2",
                 "description": "IPv6 servers", "isFolder": "0"},
            ])
        if url.endswith("/addresses/tags/"):
            return _ok([
                {"id": "1", "type": "Offline"},
                {"id": "2", "type": "Used"},
                {"id": "3", "type": "Reserved"},
            ])
        if url.endswith("/addresses/all/"):
            if self.legacy:
                return FakeResponse({}, status=404)
            return _ok(self._addresses())
        if "/subnets/" in url and url.endswith("/addresses/"):
            subnet_id = url.rstrip("/").split("/")[-2]
            return _ok([a for a in self._addresses()
                        if a["subnetId"] == subnet_id])
        raise AssertionError(f"unexpected URL: {url}")

    @staticmethod
    def _addresses():
        return [
            {"id": "100", "subnetId": "11", "ip": "10.1.1.10",
             "hostname": "checkout.example.com",
             "mac": "aa:bb:cc:11:22:33", "tag": "2",
             "description": "Checkout", "owner": "platform",
             "deviceId": "7", "port": "Gi1/0/1",
             "lastSeen": "2026-12-11 10:00:00"},
            {"id": "101", "subnetId": "11", "ip": "10.1.1.1",
             "hostname": "gw.example.com", "tag": "2",
             "is_gateway": "1"},
            {"id": "102", "subnetId": "11", "ip": "10.1.1.20",
             "tag": "3"},
            {"id": "103", "subnetId": "99", "ip": "10.9.0.5",
             "hostname": "orphan.example.com", "tag": "1"},
        ]


def _config(**overrides):
    cfg = Config(phpipam_url="https://ipam.example.com",
                 phpipam_app_id="kgapp",
                 phpipam_token="static-token")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_phpipam_builds_topology():
    session = FakeSession()
    topo = PhpIPAMConnector(session=session).discover(_config())
    ids = topo.node_ids()
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}

    # Sections are organisational: LogicalNetwork, nested PART_OF.
    assert by_id["section:customers"].label == "LogicalNetwork"
    assert ("section:hq", "PART_OF", "section:customers") in rels

    # Prefix ids match the NetBox/Infoblox convention; folder skipped;
    # IPv6 canonicalised so ids merge across IPAMs.
    assert "prefix:10.1.0.0/16" in ids
    assert "prefix:10.1.1.0/24" in ids
    assert "prefix:2001:db8:1::/64" in ids
    assert "prefix:0.0.0.0/0" not in ids
    assert ("prefix:10.1.1.0/24", "PART_OF", "section:hq") in rels
    assert ("prefix:10.1.1.0/24", "PART_OF",
            "prefix:10.1.0.0/16") in rels
    assert ("prefix:10.1.1.0/24", "MEMBER_OF", "vlan:1/10") in rels
    assert ("prefix:10.1.1.0/24", "MEMBER_OF", "vrf:corp") in rels
    assert "marked full" in by_id["prefix:10.1.1.0/24"].props[
        "description"]

    # VLAN / VRF nodes with their context.
    assert by_id["vlan:1/10"].label == "VLAN"
    assert by_id["vrf:corp"].label == "VRF"
    assert "65000:1" in by_id["vrf:corp"].props["description"]
    assert ("vrf:corp", "PART_OF", "section:hq") in rels

    # Device + management IP; SNMP secrets never enter the graph.
    assert by_id["device:core-sw-01"].label == "NetworkDevice"
    assert ("interface:core-sw-01:phpipam", "HAS_IP_ADDRESS",
            "ip:10.1.0.2") in rels
    assert ("device:core-sw-01", "PART_OF", "section:hq") in rels
    for node in topo.nodes:
        assert "must-not-leak" not in str(node.props)

    # Addresses PART_OF their prefix; tag is bookkeeping in the
    # description, never an invented up/down status.
    assert ("ip:10.1.1.10", "PART_OF", "prefix:10.1.1.0/24") in rels
    assert by_id["ip:10.1.1.10"].props["name"] == \
        "checkout.example.com"
    assert by_id["ip:10.1.1.10"].props["macAddress"] == \
        "aa:bb:cc:11:22:33"
    assert "phpIPAM state: Used" in \
        by_id["ip:10.1.1.10"].props["description"]
    assert "phpIPAM state: Reserved" in \
        by_id["ip:10.1.1.20"].props["description"]
    assert "gateway" in by_id["ip:10.1.1.1"].props["description"]
    assert ("ip:10.1.1.10", "ASSIGNED_TO",
            "interface:core-sw-01:phpipam") in rels
    # Address in an unknown subnet gets no invented prefix link.
    assert "ip:10.9.0.5" in ids
    assert not any(r[0] == "ip:10.9.0.5" and r[1] == "PART_OF"
                   for r in rels)
    for node in topo.nodes:
        assert "status" not in node.props
        assert node.props["discoverySource"] == "phpIPAM API"
        assert node.props["confidence"] == 0.9
        assert node.props["lastSeen"]

    # Static token: no auth POST, token header on every GET.
    assert session.posts == []
    assert all(h.get("phpipam-token") == "static-token"
               for _, h in session.calls)
    assert all("/api/kgapp/" in url for url, _ in session.calls)


def test_phpipam_user_token_auth():
    session = FakeSession()
    cfg = _config(phpipam_token="", phpipam_username="ro-user",
                  phpipam_password="secret")
    PhpIPAMConnector(session=session).discover(cfg)
    assert session.posts == [
        ("https://ipam.example.com/api/kgapp/user/",
         ("ro-user", "secret"))]
    assert all(h.get("phpipam-token") == "session-token"
               for _, h in session.calls)


def test_phpipam_legacy_fallbacks():
    # phpIPAM < 1.5: addresses/all/ 404s -> per-subnet lists;
    # plural vlans//vrfs/ spellings.
    session = FakeSession(legacy=True)
    topo = PhpIPAMConnector(session=session).discover(_config())
    ids = topo.node_ids()
    assert "vlan:1/10" in ids and "vrf:corp" in ids
    assert "ip:10.1.1.10" in ids
    # The orphan address (unknown subnet) is not reachable per-subnet.
    assert "ip:10.9.0.5" not in ids


def test_phpipam_export_conforms_to_shacl():
    topo = PhpIPAMConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_phpipam_needs_config():
    with pytest.raises(ConnectorError, match="PHPIPAM_URL"):
        PhpIPAMConnector(session=FakeSession()).discover(Config())
    with pytest.raises(ConnectorError, match="PHPIPAM_TOKEN"):
        PhpIPAMConnector(session=FakeSession()).discover(
            _config(phpipam_token=""))


def test_phpipam_rejected_token():
    with pytest.raises(ConnectorError, match="401"):
        PhpIPAMConnector(session=FakeSession(status=401)).discover(
            _config())
