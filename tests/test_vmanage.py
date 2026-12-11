"""Cisco SD-WAN vManage connector tests: fake transport, real shape."""

from urllib.parse import urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.vmanage import VManageConnector
from kg_builder.export import export_topology

DEVICES = [
    {"deviceId": "10.0.0.1", "system-ip": "10.0.0.1",
     "host-name": "vmanage1", "reachability": "reachable",
     "status": "normal", "personality": "vmanage",
     "device-type": "vmanage", "site-id": "1000",
     "device-model": "vmanage", "version": "20.12.1"},
    {"deviceId": "10.0.0.2", "system-ip": "10.0.0.2",
     "host-name": "vsmart1", "reachability": "reachable",
     "status": "normal", "personality": "vsmart",
     "device-type": "vsmart", "site-id": "1000",
     "device-model": "vsmart", "version": "20.12.1"},
    {"deviceId": "10.0.0.3", "system-ip": "10.0.0.3",
     "host-name": "vbond1", "reachability": "reachable",
     "status": "normal", "personality": "vbond",
     "device-type": "vbond", "site-id": "1000",
     "device-model": "vbond", "version": "20.12.1"},
    {"deviceId": "10.1.1.1", "system-ip": "10.1.1.1",
     "host-name": "edge-hub", "reachability": "reachable",
     "status": "normal", "personality": "vedge",
     "device-type": "vedge", "site-id": "100",
     "site-name": "Hub", "device-model": "vedge-cloud",
     "version": "20.12.1", "board-serial": "ABC123",
     "bfdSessions": "3", "bfdSessionsUp": 2,
     "controlConnections": "3"},
    {"deviceId": "10.2.2.2", "system-ip": "10.2.2.2",
     "host-name": "edge-branch", "reachability": "reachable",
     "status": "warning", "personality": "vedge",
     "device-type": "vedge", "site-id": "200",
     "device-model": "C8000V", "version": "17.12.1"},
    # Unreachable edge: real-time queries to it fail, but its
    # tunnel still appears from the hub side.
    {"deviceId": "10.3.3.3", "system-ip": "10.3.3.3",
     "host-name": "edge-dark", "reachability": "unreachable",
     "status": "error", "personality": "vedge",
     "device-type": "vedge", "site-id": "300",
     "device-model": "C8000V", "version": "17.12.1"},
]

BFD = {
    "10.1.1.1": [
        {"system-ip": "10.2.2.2", "site-id": 200, "state": "up",
         "local-color": "mpls", "remote-color": "mpls",
         "src-ip": "192.0.2.1", "dst-ip": "192.0.2.2",
         "encap": "ipsec", "latency": 12, "loss-percentage": 0.5,
         "jitter": 2},
        {"system-ip": "10.2.2.2", "site-id": 200, "state": "down",
         "local-color": "biz-internet",
         "remote-color": "biz-internet", "encap": "ipsec"},
        {"system-ip": "10.3.3.3", "site-id": 300, "state": "up",
         "local-color": "mpls", "remote-color": "mpls",
         "encap": "ipsec"},
        # Unmapped state: no link invented.
        {"system-ip": "10.2.2.2", "site-id": 200, "state": "weird",
         "local-color": "lte", "remote-color": "lte",
         "encap": "ipsec"},
    ],
    # Same mpls tunnel reported down from the other end: the
    # worst reported state wins.
    "10.2.2.2": [
        {"system-ip": "10.1.1.1", "site-id": 100, "state": "down",
         "local-color": "mpls", "remote-color": "mpls",
         "encap": "ipsec"},
        {"system-ip": "10.1.1.1", "site-id": 100, "state": "down",
         "local-color": "biz-internet",
         "remote-color": "biz-internet", "encap": "ipsec"},
    ],
}

CONTROL = {
    "10.1.1.1": [
        {"system-ip": "10.0.0.2", "peer-type": "vsmart",
         "state": "up", "local-color": "mpls",
         "remote-color": "default", "protocol": "dtls"},
        {"system-ip": "10.0.0.1", "peer-type": "vmanage",
         "state": "up", "local-color": "mpls",
         "remote-color": "default", "protocol": "dtls"},
        {"system-ip": "10.0.0.3", "peer-type": "vbond",
         "state": "down", "local-color": "mpls",
         "remote-color": "default", "protocol": "dtls"},
    ],
    "10.2.2.2": [
        {"system-ip": "10.0.0.2", "peer-type": "vsmart",
         "state": "up", "local-color": "biz-internet",
         "remote-color": "default", "protocol": "dtls"},
    ],
}

ALARMS = [
    {"uuid": "alarm-1", "rule_name_display": "BFD_State_Change",
     "severity": "Critical", "component": "BFD", "active": True,
     "system_ip": "10.2.2.2", "host_name": "edge-branch",
     "message": "BFD session down", "entry_time": 1700000000000},
    # Cleared: skipped even if the query returns it.
    {"uuid": "alarm-2", "rule_name_display": "Node_Down",
     "severity": "Critical", "active": False,
     "system_ip": "10.3.3.3"},
    # Unmatched device: alert kept, no MONITORS edge invented.
    {"uuid": "alarm-3", "rule_name_display": "Memory_Usage",
     "severity": "Major", "active": True,
     "host_name": "ghost"},
]


class FakeResponse:
    def __init__(self, payload=None, status=200, text=""):
        self._payload = payload or {}
        self.status_code = status
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, login_ok=True):
        self.calls = []
        self.login_ok = login_ok
        self.logged_out = False

    def post(self, url, data=None, json=None, headers=None,
             timeout=30, verify=True):
        path = urlparse(url).path
        self.calls.append(("POST", path, data, json, headers))
        if path == "/j_security_check":
            assert data == {"j_username": "reader",
                            "j_password": "secret"}
            # Failure is 200 + HTML login page; success empty body.
            return FakeResponse(
                text="" if self.login_ok
                else "<html>login page</html>")
        if path == "/dataservice/alarms":
            assert headers["X-XSRF-TOKEN"] == "token-123"
            rules = json["query"]["rules"]
            assert any(r["field"] == "active" for r in rules)
            return FakeResponse({"data": ALARMS})
        if path == "/logout":
            self.logged_out = True
            return FakeResponse()
        raise AssertionError(f"unexpected POST {url}")

    def get(self, url, params=None, headers=None, timeout=30,
            verify=True):
        path = urlparse(url).path
        params = params or {}
        self.calls.append(("GET", path, params, headers))
        if path == "/dataservice/client/token":
            return FakeResponse(text="token-123")
        assert headers["X-XSRF-TOKEN"] == "token-123"
        if path == "/dataservice/device":
            return FakeResponse({"data": DEVICES})
        if path == "/dataservice/device/bfd/sessions":
            device_id = params["deviceId"]
            if device_id == "10.3.3.3":
                return FakeResponse(status=500)  # unreachable edge
            return FakeResponse({"data": BFD[device_id]})
        if path == "/dataservice/device/control/connections":
            device_id = params["deviceId"]
            if device_id == "10.3.3.3":
                return FakeResponse(status=500)
            return FakeResponse({"data": CONTROL[device_id]})
        raise AssertionError(f"unexpected GET {url}")


def _config(**overrides):
    cfg = Config(vmanage_url="https://vmanage.example.com",
                 vmanage_username="reader",
                 vmanage_password="secret")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_vmanage_builds_overlay_and_control_graph():
    session = FakeSession()
    topo = VManageConnector(session=session).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert len(by_id) == len(topo.nodes)  # no duplicate nodes
    assert session.logged_out

    # Edges are SDWANEdge (+ Router/NetworkDevice); controllers
    # are NetworkDevice with their role described.
    hub = by_id["device:sdwan/10.1.1.1"]
    assert hub.label == "SDWANEdge"
    assert "Router" in hub.all_labels()
    assert "NetworkDevice" in hub.all_labels()
    assert hub.props["status"] == "up"
    assert hub.props["serialNumber"] == "ABC123"
    assert by_id["device:sdwan/10.0.0.2"].label == "NetworkDevice"
    assert "vSmart" in \
        by_id["device:sdwan/10.0.0.2"].props["description"]

    # Status honesty: warning -> degraded, unreachable -> down.
    assert by_id["device:sdwan/10.2.2.2"].props["status"] == \
        "degraded"
    assert by_id["device:sdwan/10.3.3.3"].props["status"] == "down"

    # Sites from site-id, named when site-name is reported.
    assert by_id["site:sdwan/100"].props["name"] == "Hub"
    assert ("device:sdwan/10.1.1.1", "LOCATED_AT",
            "site:sdwan/100") in rels
    assert ("device:sdwan/10.2.2.2", "LOCATED_AT",
            "site:sdwan/200") in rels

    # BFD tunnels deduplicated across directions; worst state
    # wins (mpls reported up by hub, down by branch -> down).
    tunnels = [n for n in topo.nodes if n.label == "VPNTunnel"]
    assert len(tunnels) == 3
    mpls = by_id["link:sdwan-bfd/10.1.1.1-10.2.2.2/mpls-mpls/ipsec"]
    assert mpls.props["status"] == "down"
    assert ("link:sdwan-bfd/10.1.1.1-10.2.2.2/mpls-mpls/ipsec",
            "TERMINATES_AT", "device:sdwan/10.1.1.1") in rels
    assert ("link:sdwan-bfd/10.1.1.1-10.2.2.2/mpls-mpls/ipsec",
            "TERMINATES_AT", "device:sdwan/10.2.2.2") in rels
    # Unreachable edge's tunnel still appears from the hub side.
    dark = by_id["link:sdwan-bfd/10.1.1.1-10.3.3.3/mpls-mpls/ipsec"]
    assert dark.props["status"] == "up"
    # Unmapped BFD state minted no lte tunnel.
    assert not any("lte" in n.id for n in tunnels)

    # Control connections: edge -> controller links with state.
    controls = [n for n in topo.nodes
                if n.id.startswith("link:sdwan-control/")]
    assert len(controls) == 4
    assert by_id["link:sdwan-control/10.1.1.1-10.0.0.3/mpls"] \
        .props["status"] == "down"
    assert ("link:sdwan-control/10.1.1.1-10.0.0.2/mpls",
            "TERMINATES_AT", "device:sdwan/10.0.0.2") in rels

    # Alarms: active only, MONITORS matched device only.
    alerts = [n for n in topo.nodes if n.label == "Alert"]
    assert len(alerts) == 2
    assert ("alert:sdwan/alarm-1", "MONITORS",
            "device:sdwan/10.2.2.2") in rels
    assert not any(r[0] == "alert:sdwan/alarm-3" and
                   r[1] == "MONITORS" for r in rels)

    for node in topo.nodes:
        assert node.props["discoverySource"] == \
            "Cisco SD-WAN vManage"
        assert node.props["confidence"] == 0.95
        assert node.props["lastSeen"]


def test_vmanage_bfd_latency_carried_when_reported():
    # Only the hub side reports the mpls session here, so its
    # latency/loss/jitter land on the tunnel.
    session = FakeSession()
    original_get = session.get

    def get(url, **kwargs):
        resp = original_get(url, **kwargs)
        if "bfd/sessions" in url and \
                (kwargs.get("params") or {}).get("deviceId") == \
                "10.2.2.2":
            return FakeResponse({"data": []})
        return resp

    session.get = get
    topo = VManageConnector(session=session).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    mpls = by_id["link:sdwan-bfd/10.1.1.1-10.2.2.2/mpls-mpls/ipsec"]
    assert mpls.props["status"] == "up"
    assert mpls.props["latencyMs"] == 12.0
    assert "loss 0.5%" in mpls.props["description"]
    assert "jitter 2 ms" in mpls.props["description"]


def test_vmanage_export_conforms_to_shacl():
    topo = VManageConnector(session=FakeSession()).discover(
        _config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_vmanage_needs_credentials():
    with pytest.raises(ConnectorError, match="VMANAGE_URL"):
        VManageConnector(session=FakeSession()).discover(Config())


def test_vmanage_login_page_means_rejected():
    with pytest.raises(ConnectorError, match="login failed"):
        VManageConnector(
            session=FakeSession(login_ok=False)).discover(_config())
