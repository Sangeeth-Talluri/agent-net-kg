"""NetBox connector tests: fake transport, real topology shape."""

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.netbox import NetBoxConnector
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
    """Maps URL substrings to paginated NetBox list responses."""

    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, params=None, timeout=30):
        self.calls.append(url)
        if "/api/dcim/sites/" in url:
            if "page=2" in url:
                return FakeResponse({"results": [
                    {"id": 2, "slug": "hq-dc", "name": "HQ DC"},
                ], "next": None})
            return FakeResponse({"results": [
                {"id": 1, "slug": "branch-101", "name": "Branch 101"},
            ], "next": "https://netbox.example.com/api/dcim/sites/?page=2"})
        if "/api/dcim/devices/" in url:
            return FakeResponse({"results": [
                {"id": 1, "name": "core-rtr-01", "role": {"slug": "router"},
                 "status": {"value": "active"}, "serial": "FTX123",
                 "device_type": {"model": "ISR4331"},
                 "site": {"slug": "branch-101"}},
                {"id": 2, "name": "acc-sw-01", "role": {"slug": "switch"},
                 "status": {"value": "active"}, "serial": "",
                 "device_type": {"model": "C9300"},
                 "site": {"slug": "branch-101"}},
                {"id": 3, "name": "fw-01", "role": {"slug": "firewall"},
                 "status": {"value": "offline"}, "serial": "PA-001",
                 "device_type": {"model": "PA-220"},
                 "site": {"slug": "hq-dc"}},
            ], "next": None})
        if "/api/circuits/circuit-terminations/" in url:
            return FakeResponse({"results": [
                {"circuit": {"id": 1}, "termination_type": "dcim.site",
                 "termination": {"slug": "branch-101"}},
                {"circuit": {"id": 1}, "termination_type": "dcim.device",
                 "termination": {"name": "core-rtr-01"}},
                {"circuit": {"id": 2}, "termination_type": "dcim.site",
                 "termination": {"slug": "hq-dc"}},
            ], "next": None})
        if "/api/circuits/circuits/" in url:
            return FakeResponse({"results": [
                {"id": 1, "cid": "NB-CKT-1", "status": {"value": "active"},
                 "commit_rate": 1000000, "provider": {"name": "ISP-A"}},
                {"id": 2, "cid": "NB-CKT-2", "status": {"value": "active"},
                 "commit_rate": 100000, "provider": {"name": "ISP-B"}},
            ], "next": None})
        if "/api/ipam/prefixes/" in url:
            return FakeResponse({"results": [
                {"prefix": "10.1.0.0/16", "site": {"slug": "branch-101"}},
            ], "next": None})
        raise AssertionError(f"unexpected URL: {url}")


def _config(**overrides):
    cfg = Config(netbox_url="https://netbox.example.com",
                 netbox_token="fake-token")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_netbox_builds_topology():
    topo = NetBoxConnector(session=FakeSession()).discover(_config())
    ids = topo.node_ids()
    by_id = {n.id: n for n in topo.nodes}
    assert "site:branch-101" in ids and "site:hq-dc" in ids  # pagination
    assert by_id["device:core-rtr-01"].label == "Router"
    assert by_id["device:acc-sw-01"].label == "Switch"
    assert by_id["device:fw-01"].label == "Firewall"
    assert by_id["device:fw-01"].props["status"] == "down"
    assert by_id["link:NB-CKT-1"].props["bandwidthMbps"] == 1000
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert ("device:core-rtr-01", "LOCATED_AT", "site:branch-101") in rels
    assert ("site:branch-101", "USES_CIRCUIT", "link:NB-CKT-1") in rels
    assert ("carrier:isp-a", "PROVIDES_CONNECTIVITY_TO",
            "site:branch-101") in rels
    assert ("link:NB-CKT-1", "TERMINATES_AT", "device:core-rtr-01") in rels
    assert ("prefix:10.1.0.0/16", "LOCATED_AT", "site:branch-101") in rels
    for node in topo.nodes:
        assert node.props["discoverySource"] == "NetBox API"
        assert node.props["confidence"] == 0.9
        assert node.props["lastSeen"]


def test_netbox_site_filter():
    topo = NetBoxConnector(session=FakeSession()).discover(
        _config(netbox_site="branch-101"))
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert ("site:branch-101", "USES_CIRCUIT", "link:NB-CKT-1") in rels
    assert ("site:hq-dc", "USES_CIRCUIT", "link:NB-CKT-2") not in rels


def test_netbox_export_conforms_to_shacl():
    topo = NetBoxConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_netbox_needs_credentials():
    with pytest.raises(ConnectorError, match="NETBOX_URL"):
        NetBoxConnector(session=FakeSession()).discover(Config())
