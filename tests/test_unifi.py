"""UniFi connector tests: fake Integration API transport, real shape.

Payloads follow the official Network Integration API OpenAPI
v11.1.61 schemas (developer.ui.com): paged envelopes with
offset/limit/count/totalCount/data, device features/state enums,
client uplinkDeviceId, zone networkIds, policy source/destination
zoneIds.
"""

from urllib.parse import urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.unifi import UniFiConnector, _api_base
from kg_builder.export import export_topology

SITE = "11111111-1111-1111-1111-111111111111"
GW = "22222222-2222-2222-2222-222222222222"
SW = "33333333-3333-3333-3333-333333333333"
AP = "44444444-4444-4444-4444-444444444444"
NET_LAN = "55555555-5555-5555-5555-555555555555"
NET_GUEST = "66666666-6666-6666-6666-666666666666"
ZONE_INTERNAL = "77777777-7777-7777-7777-777777777777"
ZONE_GUEST = "88888888-8888-8888-8888-888888888888"
ZONE_EXTERNAL = "99999999-9999-9999-9999-999999999999"


def _page(items):
    return {"offset": 0, "limit": 200, "count": len(items),
            "totalCount": len(items), "data": items}


def _device(id_, name, model, mac, ip, state, features, interfaces):
    return {"id": id_, "name": name, "model": model,
            "macAddress": mac, "ipAddress": ip, "state": state,
            "supported": True, "firmwareVersion": "4.1.9",
            "firmwareUpdatable": False, "features": features,
            "interfaces": interfaces}


LISTS = {
    "/v1/sites": [
        {"id": SITE, "internalReference": "default",
         "name": "Branch 101"},
    ],
    f"/v1/sites/{SITE}/devices": [
        _device(GW, "udm-branch", "UDM-Pro", "aa:bb:cc:00:00:01",
                "192.168.1.1", "ONLINE",
                ["gateway", "switching", "accessPoint"],
                ["ports", "radios"]),
        _device(SW, "usw-branch", "USW-24-PoE", "aa:bb:cc:00:00:02",
                "192.168.1.2", "ONLINE", ["switching"], ["ports"]),
        _device(AP, "uap-lobby", "U6-Pro", "aa:bb:cc:00:00:03",
                "192.168.1.3", "OFFLINE", ["accessPoint"], ["radios"]),
        _device("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "uap-back",
                "U6-Lite", "aa:bb:cc:00:00:04", "192.168.1.4",
                "UPDATING", ["accessPoint"], ["radios"]),
        _device("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "usp-pdu",
                "USP-PDU-Pro", "aa:bb:cc:00:00:05", "0.0.0.0",
                "PENDING_ADOPTION", [], []),
    ],
    f"/v1/sites/{SITE}/networks": [
        {"id": NET_LAN, "name": "LAN", "vlanId": 1, "enabled": True,
         "default": True, "management": "GATEWAY",
         "metadata": {"origin": "SYSTEM"}},
        {"id": NET_GUEST, "name": "Guest", "vlanId": 20,
         "enabled": True, "default": False, "management": "GATEWAY",
         "metadata": {"origin": "USER"}},
        {"id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
         "name": "IoT", "vlanId": 30, "enabled": False,
         "default": False, "management": "SWITCH", "deviceId": SW,
         "metadata": {"origin": "USER"}},
    ],
    f"/v1/sites/{SITE}/firewall/zones": [
        {"id": ZONE_INTERNAL, "name": "Internal",
         "networkIds": [NET_LAN],
         "metadata": {"origin": "SYSTEM"}},
        {"id": ZONE_GUEST, "name": "Guest",
         "networkIds": [NET_GUEST],
         "metadata": {"origin": "SYSTEM"}},
        {"id": ZONE_EXTERNAL, "name": "External",
         "networkIds": ["dddddddd-dddd-dddd-dddd-dddddddddddd"],
         "metadata": {"origin": "SYSTEM"}},
    ],
    f"/v1/sites/{SITE}/firewall/policies": [
        {"id": "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
         "name": "Block guest to LAN", "enabled": True, "index": 100,
         "action": {"type": "BLOCK"},
         "source": {"zoneId": ZONE_GUEST},
         "destination": {"zoneId": ZONE_INTERNAL,
                         "trafficFilter": {
                             "type": "NETWORK",
                             "networkIds": [NET_LAN]}},
         "ipProtocolScope": {"ipVersion": "IPV4_AND_IPV6"},
         "loggingEnabled": True, "reportFlowEnabled": False,
         "metadata": {"origin": "USER"}},
        {"id": "ffffffff-ffff-ffff-ffff-ffffffffffff",
         "name": "Allow LAN out", "enabled": False, "index": 200,
         "action": {"type": "ALLOW"},
         "source": {"zoneId": ZONE_INTERNAL},
         "destination": {"zoneId": ZONE_EXTERNAL},
         "ipProtocolScope": {"ipVersion": "IPV4"},
         "loggingEnabled": False, "reportFlowEnabled": False,
         "metadata": {"origin": "USER"}},
    ],
    f"/v1/sites/{SITE}/clients": [
        {"id": "12121212-1212-1212-1212-121212121212",
         "name": "pos-terminal-1", "type": "WIRED",
         "access": {"type": "DEFAULT"},
         "connectedAt": "2026-12-11T12:00:00Z",
         "ipAddress": "192.168.1.50",
         "macAddress": "aa:bb:cc:00:01:01", "uplinkDeviceId": SW},
        {"id": "34343434-3434-3434-3434-343434343434",
         "name": "guest-phone", "type": "WIRELESS",
         "access": {"type": "GUEST", "authorized": False},
         "connectedAt": "2026-12-11T12:05:00Z",
         "ipAddress": "192.168.20.50",
         "macAddress": "aa:bb:cc:00:01:02", "uplinkDeviceId": AP},
        {"id": "56565656-5656-5656-5656-565656565656",
         "name": "vpn-laptop", "type": "VPN",
         "access": {"type": "DEFAULT"},
         "ipAddress": "192.168.99.2"},
    ],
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
    """Serves LISTS by path; records calls; can page or 404."""

    def __init__(self, status=200, paged=False, missing=()):
        self.calls = []
        self.status = status
        self.paged = paged
        self.missing = missing

    def get(self, url, params=None, headers=None, timeout=None,
            verify=None):
        self.calls.append((url, params, headers, verify))
        path = urlparse(url).path
        # Strip the /proxy/network/integration prefix.
        path = path[path.index("/v1/"):] if "/v1/" in path else path
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        if any(path.endswith(m) for m in self.missing):
            return FakeResponse({}, status=404)
        items = LISTS.get(path)
        if items is None:
            return FakeResponse({}, status=404)
        if self.paged and path.endswith("/devices"):
            offset = (params or {}).get("offset", 0)
            page = items[offset:offset + 2]
            return FakeResponse({"offset": offset, "limit": 2,
                                 "count": len(page),
                                 "totalCount": len(items),
                                 "data": page})
        return FakeResponse(_page(items))


def _config():
    return Config(unifi_url="https://192.168.1.1",
                  unifi_api_key="test-key")


def _nodes(topo):
    return {n.id: n for n in topo.nodes}


def _rels(topo, type_):
    return {(r.start_id, r.end_id) for r in topo.rels if r.type == type_}


def test_unifi_builds_site_device_vlan_firewall_client_graph():
    session = FakeSession()
    topo = UniFiConnector(session=session).discover(_config())
    nodes = _nodes(topo)
    assert len(nodes) == len(topo.nodes)  # no duplicates

    # API key auth, read-only GETs against the Integration prefix.
    assert all(c[2]["X-API-KEY"] == "test-key" for c in session.calls)
    assert all("/proxy/network/integration/v1/" in c[0]
               for c in session.calls)
    assert all(c[3] is True for c in session.calls)  # TLS verify on

    site = nodes["site:unifi-default"]
    assert site.label == "Site" and site.props["name"] == "Branch 101"

    gateway = nodes["device:udm-branch"]
    assert gateway.label == "Firewall"
    assert "Router" in gateway.labels
    assert "NetworkDevice" in gateway.labels
    assert gateway.props["status"] == "up"
    assert gateway.props["model"] == "UDM-Pro"
    assert gateway.props["hostname"] == "udm-branch"
    assert ("device:udm-branch", "site:unifi-default") in \
        _rels(topo, "LOCATED_AT")
    assert "ip:192.168.1.1" in nodes

    switch = nodes["device:usw-branch"]
    assert switch.label == "AccessSwitch"
    assert "Switch" in switch.labels
    assert switch.props["status"] == "up"

    # OFFLINE is down, UPDATING/PENDING_ADOPTION degraded — never up.
    assert nodes["device:uap-lobby"].label == "AccessPoint"
    assert nodes["device:uap-lobby"].props["status"] == "down"
    assert nodes["device:uap-back"].props["status"] == "degraded"
    assert nodes["device:usp-pdu"].label == "NetworkDevice"
    assert nodes["device:usp-pdu"].props["status"] == "degraded"
    # 0.0.0.0 means no address reported: none invented.
    assert "ip:0.0.0.0" not in nodes

    lan = nodes["vlan:default/1"]
    assert lan.label == "VLAN" and "LogicalNetwork" in lan.labels
    assert ("vlan:default/1", "site:unifi-default") in \
        _rels(topo, "PART_OF")
    assert "disabled" in nodes["vlan:default/30"].props["description"]
    assert "usw-branch" in nodes["vlan:default/30"].props["description"]

    assert nodes["zone:default/internal"].label == "SecurityZone"
    assert ("vlan:default/1", "zone:default/internal") in \
        _rels(topo, "IN_ZONE")
    assert ("vlan:default/20", "zone:default/guest") in \
        _rels(topo, "IN_ZONE")
    # The External zone's WAN id is not a network: skipped, not stubbed.
    assert len([n for n in topo.nodes if n.label == "VLAN"]) == 3

    policy = nodes["policy:default/unifi-firewall"]
    assert policy.label == "FirewallPolicy"
    assert ("policy:default/unifi-firewall", "device:udm-branch") in \
        _rels(topo, "APPLIES_TO")
    block = nodes["rule:default/100-block-guest-to-lan"]
    assert block.label == "FirewallRule"
    assert block.props["action"] == "deny"
    assert "BLOCK" in block.props["description"]
    assert "guest -> internal" in block.props["description"]
    assert ("rule:default/100-block-guest-to-lan",
            "policy:default/unifi-firewall") in _rels(topo, "ENFORCED_BY")
    allow = nodes["rule:default/200-allow-lan-out"]
    assert allow.props["action"] == "allow"
    assert "disabled" in allow.props["description"]

    pos = nodes["server:aa:bb:cc:00:01:01"]
    assert pos.label == "Server"
    assert pos.props["name"] == "pos-terminal-1"
    assert "status" not in pos.props  # connectedAt is not health
    assert "ip:192.168.1.50" in nodes
    assert ("server:aa:bb:cc:00:01:01", "device:usw-branch") in \
        _rels(topo, "DEPENDS_ON")
    guest = nodes["server:aa:bb:cc:00:01:02"]
    assert "not yet authorized" in guest.props["description"]
    assert ("server:aa:bb:cc:00:01:02", "device:uap-lobby") in \
        _rels(topo, "DEPENDS_ON")
    # VPN client has no uplink device: no edge invented.
    vpn = nodes["server:vpn-laptop"]
    assert not [r for r in topo.rels
                if r.type == "DEPENDS_ON"
                and r.start_id == vpn.id]

    for node in topo.nodes:
        assert node.props["discoverySource"] == "UniFi Network API"
        assert node.props["confidence"] == 0.95
        assert node.props["lastSeen"]


def test_unifi_pages_list_endpoints():
    topo = UniFiConnector(session=FakeSession(paged=True)).discover(
        _config())
    devices = [n for n in topo.nodes if n.id.startswith("device:")]
    assert len(devices) == 5


def test_unifi_firewall_api_absent_on_older_network():
    session = FakeSession(missing=("/firewall/zones",
                                   "/firewall/policies"))
    topo = UniFiConnector(session=session).discover(_config())
    labels = {n.label for n in topo.nodes}
    assert "SecurityZone" not in labels
    assert "FirewallPolicy" not in labels
    assert "AccessPoint" in labels  # the rest of the site still counts


def test_unifi_api_base_normalization():
    assert _api_base("https://192.168.1.1") == \
        "https://192.168.1.1/proxy/network/integration/v1"
    assert _api_base("https://192.168.1.1/proxy/network/integration") == \
        "https://192.168.1.1/proxy/network/integration/v1"
    assert _api_base(
        "https://192.168.1.1/proxy/network/integration/v1/") == \
        "https://192.168.1.1/proxy/network/integration/v1"
    assert _api_base(
        "https://api.ui.com/v1/connector/consoles/abc") == \
        "https://api.ui.com/v1/connector/consoles/abc" \
        "/proxy/network/integration/v1"


def test_unifi_export_conforms_to_shacl():
    topo = UniFiConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_unifi_needs_credentials():
    with pytest.raises(ConnectorError, match="UNIFI_URL"):
        UniFiConnector(session=FakeSession()).discover(Config())


def test_unifi_rejected_api_key():
    with pytest.raises(ConnectorError, match="401"):
        UniFiConnector(session=FakeSession(status=401)).discover(
            _config())
