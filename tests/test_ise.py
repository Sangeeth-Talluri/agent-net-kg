"""Cisco ISE connector tests: fake ERS/MnT transport, real shapes."""

from urllib.parse import parse_qs, urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.ise import ISEConnector
from kg_builder.export import export_topology

ERS = "/ers/config"

SECRET = "radius-shared-secret-value"
TACACS_SECRET = "tacacs-shared-secret-value"
SNMP_COMMUNITY = "snmp-community-value"

# Collection -> detail objects. List summaries are derived from
# these (id/name), details are served wrapped in their envelope.
DETAILS = {
    "networkdevice": [
        {"id": "nad-1", "name": "access-sw-01",
         "description": "Building 1 access switch",
         "modelName": "C9300-48P", "coaPort": 1700,
         "NetworkDeviceIPList": [
             {"ipaddress": "10.10.0.2", "mask": 32}],
         "NetworkDeviceGroupList": [
             "Device Type#All Device Types#Switches",
             "Location#All Locations#Building1",
             "IPSEC#Is IPSEC Device#No"],
         "authenticationSettings": {
             "networkProtocol": "RADIUS",
             "radiusSharedSecret": SECRET,
             "keyEncryptionKey": "key-wrap-secret-value"},
         "tacacsSettings": {"sharedSecret": TACACS_SECRET},
         "snmpSettings": {"roCommunity": SNMP_COMMUNITY}},
        # Subnet-registered NAD range: described, no host minted.
        {"id": "nad-2", "name": "branch-wlcs",
         "NetworkDeviceIPList": [
             {"ipaddress": "10.20.0.0", "mask": 24}],
         "NetworkDeviceGroupList": [
             "Device Type#All Device Types#Wireless Controllers",
             "Location#All Locations"]},
    ],
    "endpointgroup": [
        {"id": "grp-1", "name": "Printers",
         "description": "MAB printers", "systemDefined": False},
        {"id": "grp-2", "name": "Unknown", "systemDefined": True},
    ],
    "sgt": [
        {"id": "sgt-1", "name": "Employees", "value": 10,
         "description": "Employee endpoints"},
        {"id": "sgt-2", "name": "IoT_Devices", "value": 30},
    ],
    "authorizationprofile": [
        {"id": "authz-1", "name": "Employee_VLAN10",
         "accessType": "ACCESS_ACCEPT",
         "vlan": {"nameID": "10", "tagID": 1},
         "securityGroup": "Employees"},
        {"id": "authz-2", "name": "IoT_Restricted",
         "accessType": "ACCESS_ACCEPT",
         "daclName": "IoT-ACL", "securityGroup": "IoT_Devices"},
    ],
}

ENVELOPES = {
    "networkdevice": "NetworkDevice",
    "endpointgroup": "EndpointGroup",
    "sgt": "SGT",
    "authorizationprofile": "AuthorizationProfile",
}

SESSIONS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<activeList noOfActiveSession="3">
  <activeSession>
    <user_name>alice</user_name>
    <calling_station_id>AA:BB:CC:DD:EE:01</calling_station_id>
    <nas_ip_address>10.10.0.2</nas_ip_address>
    <framed_ip_address>10.10.1.50</framed_ip_address>
    <nas_port_id>GigabitEthernet1/0/5</nas_port_id>
    <identity_group>Printers</identity_group>
    <security_group>Employees</security_group>
  </activeSession>
  <activeSession>
    <user_name>printer-7</user_name>
    <calling_station_id>AA-BB-CC-DD-EE-02</calling_station_id>
    <nas_ip_address>10.99.0.2</nas_ip_address>
  </activeSession>
  <activeSession>
    <user_name>over-the-cap</user_name>
    <calling_station_id>AA:BB:CC:DD:EE:03</calling_station_id>
    <nas_ip_address>10.10.0.2</nas_ip_address>
  </activeSession>
</activeList>
"""


class FakeResponse:
    def __init__(self, payload=None, status=200, content=b""):
        self._payload = payload or {}
        self.status_code = status
        self.content = content

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    """Maps ERS/MnT paths to canned SearchResult/detail/XML shapes."""

    def __init__(self, status=200, mnt_status=200, paged=False):
        self.calls = []
        self.status = status
        self.mnt_status = mnt_status
        self.paged = paged

    def get(self, url, auth=None, timeout=30, verify=True,
            headers=None):
        self.calls.append(url)
        assert auth == ("ers-operator", "secret")
        parsed = urlparse(url)
        path = parsed.path
        if self.status != 200:
            return FakeResponse(status=self.status)
        if path == "/admin/API/mnt/Session/ActiveList":
            if self.mnt_status != 200:
                return FakeResponse(status=self.mnt_status)
            return FakeResponse(content=SESSIONS_XML)
        assert path.startswith(ERS + "/"), f"unexpected call: {url}"
        rest = path[len(ERS) + 1:].split("/")
        resource, obj_id = rest[0], rest[1] if len(rest) > 1 else None
        assert resource in DETAILS, f"unexpected resource: {url}"
        objects = DETAILS[resource]
        if obj_id:
            detail = next(o for o in objects if o["id"] == obj_id)
            return FakeResponse({ENVELOPES[resource]: detail})
        summaries = [{"id": o["id"], "name": o["name"],
                      "link": {"href": f"https://ise:9060{path}/"
                                       f"{o['id']}"}}
                     for o in objects]
        if self.paged and resource == "networkdevice":
            page = int(parse_qs(parsed.query)["page"][0])
            chunk = summaries[page - 1:page]
            return FakeResponse({"SearchResult": {
                "total": len(summaries), "resources": chunk}})
        return FakeResponse({"SearchResult": {
            "total": len(summaries), "resources": summaries}})


def _config(**overrides):
    cfg = Config(ise_url="https://ise.example.com:9060",
                 ise_username="ers-operator", ise_password="secret",
                 ise_max_sessions=2)
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_ise_builds_identity_policy_graph():
    topo = ISEConnector(session=FakeSession()).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert len(by_id) == len(topo.nodes)  # no duplicate nodes

    # NAD: role from Device Type group, site from Location group,
    # management IP attached.
    nad = by_id["device:ise/access-sw-01"]
    assert nad.label == "Switch"
    assert "NetworkDevice" in nad.all_labels()
    assert nad.props["hostname"] == "access-sw-01"
    assert nad.props["model"] == "C9300-48P"
    assert "auth RADIUS" in nad.props["description"]
    assert ("device:ise/access-sw-01", "LOCATED_AT",
            "site:Building1") in rels
    assert by_id["site:Building1"].label == "Site"
    iface = "interface:ise/access-sw-01:mgmt"
    assert (iface, "HAS_IP_ADDRESS", "ip:10.10.0.2") in rels

    # Subnet-registered NAD: WLC role, subnet described not minted,
    # catch-all Location root mints no site.
    wlc = by_id["device:ise/branch-wlcs"]
    assert wlc.label == "WirelessController"
    assert "10.20.0.0/24" in wlc.props["description"]
    assert "ip:10.20.0.0" not in by_id
    assert not any(r[0] == "device:ise/branch-wlcs"
                   and r[1] == "LOCATED_AT" for r in rels)

    # Identity groups and SGTs are security zones.
    assert by_id["zone:ise/endpoint-group/Printers"].label == \
        "SecurityZone"
    sgt = by_id["zone:ise/sgt/Employees"]
    assert sgt.label == "SecurityZone"
    assert "SGT value 10" in sgt.props["description"]

    # Authorization profiles: policy nodes, SGT segment applied.
    policy = by_id["policy:ise/authz/Employee_VLAN10"]
    assert policy.label == "FirewallPolicy"
    assert "VLAN 10" in policy.props["description"]
    assert ("policy:ise/authz/Employee_VLAN10", "APPLIES_TO",
            "zone:ise/sgt/Employees") in rels
    assert "dACL IoT-ACL" in \
        by_id["policy:ise/authz/IoT_Restricted"].props["description"]

    # Sessions (bounded at 2): endpoint on its NAD, in its group
    # and SGT, with framed IP. Third session is over the cap.
    endpoint = by_id["server:ise/endpoint/AABBCCDDEE01"]
    assert endpoint.label == "Server"
    assert "user alice" in endpoint.props["description"]
    assert ("server:ise/endpoint/AABBCCDDEE01", "DEPENDS_ON",
            "device:ise/access-sw-01") in rels
    assert ("server:ise/endpoint/AABBCCDDEE01", "MEMBER_OF",
            "zone:ise/endpoint-group/Printers") in rels
    assert ("server:ise/endpoint/AABBCCDDEE01", "MEMBER_OF",
            "zone:ise/sgt/Employees") in rels
    ep_iface = "interface:ise/endpoint/AABBCCDDEE01"
    assert (ep_iface, "HAS_IP_ADDRESS", "ip:10.10.1.50") in rels
    assert "server:ise/endpoint/AABBCCDDEE03" not in by_id
    # Unmatched NAS IP: referenced stub, edge kept.
    assert "not returned" in \
        by_id["device:ise/nad/10.99.0.2"].props["description"]
    assert ("server:ise/endpoint/AABBCCDDEE02", "DEPENDS_ON",
            "device:ise/nad/10.99.0.2") in rels

    # Policy presence is not enforcement: no invented status.
    for node in topo.nodes:
        assert "status" not in node.props
        assert node.props["discoverySource"] == "Cisco ISE ERS API"
        assert node.props["confidence"] == 0.9
        assert node.props["lastSeen"]


def test_ise_secrets_never_enter_the_graph():
    topo = ISEConnector(session=FakeSession()).discover(_config())
    for node in topo.nodes:
        for value in node.props.values():
            text = str(value)
            assert SECRET not in text
            assert TACACS_SECRET not in text
            assert SNMP_COMMUNITY not in text
            assert "key-wrap-secret-value" not in text


def test_ise_pages_ers_collections(monkeypatch):
    # Force one-object pages to prove SearchResult paging is followed.
    monkeypatch.setattr("kg_builder.connectors.ise.PAGE_SIZE", 1)
    topo = ISEConnector(session=FakeSession(paged=True)) \
        .discover(_config())
    assert any(n.id == "device:ise/access-sw-01" for n in topo.nodes)
    assert any(n.id == "device:ise/branch-wlcs" for n in topo.nodes)


def test_ise_mnt_absent_is_tolerated():
    # Dedicated PAN: no MnT, sessions overlay simply absent.
    topo = ISEConnector(session=FakeSession(mnt_status=404)) \
        .discover(_config())
    assert not any(n.id.startswith("server:ise/endpoint/")
                   for n in topo.nodes)
    assert any(n.id == "device:ise/access-sw-01" for n in topo.nodes)


def test_ise_sessions_can_be_disabled():
    session = FakeSession()
    topo = ISEConnector(session=session).discover(
        _config(ise_max_sessions=0))
    assert not any("ActiveList" in url for url in session.calls)
    assert not any(n.id.startswith("server:ise/endpoint/")
                   for n in topo.nodes)


def test_ise_export_conforms_to_shacl():
    topo = ISEConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_ise_needs_credentials():
    with pytest.raises(ConnectorError, match="ISE_URL"):
        ISEConnector(session=FakeSession()).discover(Config())


def test_ise_rejected_credentials():
    with pytest.raises(ConnectorError, match="401"):
        ISEConnector(session=FakeSession(status=401)).discover(
            _config())
