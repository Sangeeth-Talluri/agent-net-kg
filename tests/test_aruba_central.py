"""Aruba Central connector tests: fake API Gateway transport.

Payloads follow the Classic Central vendor-documented shapes
(developer.arubanetworks.com + API reference guide + published
example responses): monitoring lists keyed aps/switches/gateways/
clients with count/total paging, device status Up/Down, client
associated_device_name/mac, notifications with state Open/Close.
"""

from urllib.parse import urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.aruba_central import ArubaCentralConnector
from kg_builder.connectors.base import ConnectorError
from kg_builder.export import export_topology

LISTS = {
    "/central/v2/sites": ("sites", [
        {"site_id": 9, "site_name": "Branch 101",
         "site_address": {"address": "1 Main St", "city": "Austin",
                          "state": "TX", "country": "US"}},
    ]),
    "/monitoring/v2/aps": ("aps", [
        {"name": "ap-lobby", "serial": "CNAP000001",
         "macaddr": "aa:bb:cc:00:00:03", "model": "AP-515",
         "ip_address": "192.168.1.3", "status": "Up",
         "firmware_version": "8.10.0.0", "group_name": "branch",
         "site": "Branch 101",
         "radios": [
             {"index": 0, "radio_name": "RADIO 5 GHz", "band": 1,
              "radio_type": "802.11ax", "status": "Up"},
             {"index": 1, "radio_name": "RADIO 2.4 GHz", "band": 0,
              "radio_type": "802.11ax", "status": "Down"},
         ]},
        {"name": "ap-back", "serial": "CNAP000002",
         "macaddr": "aa:bb:cc:00:00:04", "model": "AP-505",
         "ip_address": "192.168.1.4", "status": "Down",
         "firmware_version": "8.10.0.0", "group_name": "branch",
         "site": "Branch 101", "radios": []},
    ]),
    "/monitoring/v1/switches": ("switches", [
        {"name": "sw-branch", "serial": "CNSW000001",
         "macaddr": "aa:bb:cc:00:00:02", "model": "2930F",
         "ip_address": "192.168.1.2", "status": "Up",
         "firmware_version": "16.11.0001", "group_name": "branch",
         "site": "Branch 101", "switch_type": "AOS-S"},
    ]),
    "/monitoring/v1/gateways": ("gateways", [
        {"name": "gw-branch", "serial": "CNGW000001",
         "macaddr": "aa:bb:cc:00:00:01", "model": "9004",
         "ip_address": "192.168.1.1", "status": "Up",
         "firmware_version": "8.10.0.0", "group_name": "branch",
         "site": "Branch 101", "role": "Branch Gateway"},
    ]),
    "/monitoring/v1/clients/wireless": ("clients", [
        {"name": "guest-phone", "macaddr": "aa:bb:cc:00:01:02",
         "ip_address": "192.168.20.50", "network": "Guest",
         "associated_device_name": "ap-lobby",
         "associated_device_mac": "aa:bb:cc:00:00:03",
         "site": "Branch 101"},
        {"name": "orphan-tablet", "macaddr": "aa:bb:cc:00:01:03",
         "ip_address": "192.168.20.51",
         "associated_device_name": "ap-gone"},
    ]),
    "/monitoring/v1/clients/wired": ("clients", [
        {"name": "pos-terminal-1", "macaddr": "aa:bb:cc:00:01:01",
         "ip_address": "192.168.1.50", "vlan": 10,
         "associated_device_name": "sw-branch",
         "associated_device_mac": "aa:bb:cc:00:00:02",
         "site": "Branch 101"},
    ]),
    "/central/v1/notifications": ("notifications", [
        {"id": "2", "severity": "Major", "type": "AP disconnected",
         "state": "Open", "acknowledged": True,
         "description": "AP with Name ap-back and MAC address "
                        "aa:bb:cc:00:00:04 disconnected",
         "group_name": "branch", "timestamp": 1765000000},
        {"id": "3", "severity": "Minor", "type": "Switch rebooted",
         "state": "Close",
         "description": "Switch sw-branch rebooted"},
    ]),
}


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
    """Serves LISTS by path; records calls; can page/404/fail."""

    def __init__(self, status=200, paged=False, missing=()):
        self.calls = []
        self.posts = []
        self.status = status
        self.paged = paged
        self.missing = missing

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append((url, data, headers))
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        return FakeResponse({"access_token": "minted-token",
                             "refresh_token": "rotated"})

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers))
        path = urlparse(url).path
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        if any(path.endswith(m) for m in self.missing):
            return FakeResponse({}, status=404)
        entry = LISTS.get(path)
        if entry is None:
            return FakeResponse({}, status=404)
        key, items = entry
        if self.paged and path.endswith("/aps"):
            offset = (params or {}).get("offset", 0)
            page = items[offset:offset + 1]
            return FakeResponse({"count": len(page),
                                 "total": len(items), key: page})
        return FakeResponse({"count": len(items),
                             "total": len(items), key: items})


def _config(**kw):
    base = {"aruba_central_base_url":
            "https://apigw-uswest4.central.arubanetworks.com",
            "aruba_central_access_token": "test-token"}
    base.update(kw)
    return Config(**base)


def _nodes(topo):
    return {n.id: n for n in topo.nodes}


def _rels(topo, type_):
    return {(r.start_id, r.end_id) for r in topo.rels
            if r.type == type_}


def test_aruba_builds_site_device_client_alert_graph():
    session = FakeSession()
    topo = ArubaCentralConnector(session=session).discover(_config())
    nodes = _nodes(topo)
    assert len(nodes) == len(topo.nodes)  # no duplicates
    assert not session.posts  # access token used as given
    assert all(c[2]["Authorization"] == "Bearer test-token"
               for c in session.calls)

    site = nodes["site:aruba-9"]
    assert site.label == "Site"
    assert site.props["name"] == "Branch 101"
    assert "Austin" in site.props["description"]

    ap = nodes["device:ap-lobby"]
    assert ap.label == "AccessPoint"
    assert ap.props["status"] == "up"
    assert ap.props["model"] == "AP-515"
    assert ap.props["serialNumber"] == "CNAP000001"
    assert ("device:ap-lobby", "site:aruba-9") in \
        _rels(topo, "LOCATED_AT")
    assert "ip:192.168.1.3" in nodes
    # Radio status is carried honestly, per radio.
    assert nodes["interface:ap-lobby:radio-5-ghz"] \
        .props["status"] == "up"
    assert nodes["interface:ap-lobby:radio-2-4-ghz"] \
        .props["status"] == "down"

    # Down is down — never invented up.
    assert nodes["device:ap-back"].props["status"] == "down"

    switch = nodes["device:sw-branch"]
    assert switch.label == "AccessSwitch"
    assert "Switch" in switch.labels
    assert switch.props["status"] == "up"

    gateway = nodes["device:gw-branch"]
    assert gateway.label == "Firewall"
    assert "Router" in gateway.labels
    assert "SDWANEdge" in gateway.labels

    phone = nodes["server:aa:bb:cc:00:01:02"]
    assert phone.label == "Server"
    assert "status" not in phone.props  # association is not health
    assert "ip:192.168.20.50" in nodes
    assert ("server:aa:bb:cc:00:01:02", "device:ap-lobby") in \
        _rels(topo, "DEPENDS_ON")
    assert ("server:aa:bb:cc:00:01:01", "device:sw-branch") in \
        _rels(topo, "DEPENDS_ON")
    # Associated device not in the lists: no edge invented.
    orphan = nodes["server:aa:bb:cc:00:01:03"]
    assert not [r for r in topo.rels
                if r.type == "DEPENDS_ON"
                and r.start_id == orphan.id]

    alert = nodes["alert:aruba-2"]
    assert alert.label == "Alert"
    assert alert.props["name"] == "AP disconnected"
    assert "Major" in alert.props["description"]
    assert "acknowledged" in alert.props["description"]
    assert ("alert:aruba-2", "device:ap-back") in \
        _rels(topo, "MONITORS")
    # Closed notifications are not active alerts.
    assert "alert:aruba-3" not in nodes

    for node in topo.nodes:
        assert node.props["discoverySource"] == "Aruba Central API"
        assert node.props["lastSeen"]


def test_aruba_refresh_token_mints_access_token():
    session = FakeSession()
    config = _config(aruba_central_access_token="",
                     aruba_central_client_id="cid",
                     aruba_central_client_secret="secret",
                     aruba_central_refresh_token="refresh")
    ArubaCentralConnector(session=session).discover(config)
    assert len(session.posts) == 1
    url, data, _ = session.posts[0]
    assert url.endswith("/oauth2/token")
    assert data["grant_type"] == "refresh_token"
    assert data["client_id"] == "cid"
    assert all(c[2]["Authorization"] == "Bearer minted-token"
               for c in session.calls)


def test_aruba_pages_list_endpoints():
    topo = ArubaCentralConnector(
        session=FakeSession(paged=True)).discover(_config())
    aps = [n for n in topo.nodes if n.label == "AccessPoint"]
    assert len(aps) == 2


def test_aruba_clients_alerts_absent_is_tolerated():
    session = FakeSession(missing=("/clients/wireless",
                                   "/clients/wired",
                                   "/notifications"))
    topo = ArubaCentralConnector(session=session).discover(_config())
    labels = {n.label for n in topo.nodes}
    assert "Alert" not in labels
    assert "Server" not in labels
    assert "AccessPoint" in labels  # devices still count


def test_aruba_export_conforms_to_shacl():
    topo = ArubaCentralConnector(
        session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_aruba_needs_base_url_and_credentials():
    with pytest.raises(ConnectorError,
                       match="ARUBA_CENTRAL_BASE_URL"):
        ArubaCentralConnector(session=FakeSession()).discover(
            Config())
    with pytest.raises(ConnectorError,
                       match="ARUBA_CENTRAL_CLIENT_ID"):
        ArubaCentralConnector(session=FakeSession()).discover(
            _config(aruba_central_access_token=""))


def test_aruba_rejected_token_and_rate_limit():
    with pytest.raises(ConnectorError, match="401"):
        ArubaCentralConnector(
            session=FakeSession(status=401)).discover(_config())
    with pytest.raises(ConnectorError, match="rate limit"):
        ArubaCentralConnector(
            session=FakeSession(status=429)).discover(_config())
