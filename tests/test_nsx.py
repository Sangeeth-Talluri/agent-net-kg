"""VMware NSX connector tests: fake Policy API transport, real shape."""

from urllib.parse import urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.base import ConnectorError
from kg_builder.connectors.nsx import NSXConnector
from kg_builder.export import export_topology

INFRA = "/policy/api/v1/infra"

# Path -> results, in the Policy API's shapes: id/display_name,
# /infra/... reference paths, results envelopes.
ROUTES = {
    f"{INFRA}/tier-0s": [
        {"id": "t0-main", "display_name": "Tier-0-Main",
         "ha_mode": "ACTIVE_STANDBY",
         "path": "/infra/tier-0s/t0-main"},
    ],
    f"{INFRA}/tier-1s": [
        {"id": "t1-app", "display_name": "Tier-1-App",
         "tier0_path": "/infra/tier-0s/t0-main",
         "route_advertisement_types": ["TIER1_CONNECTED"],
         "path": "/infra/tier-1s/t1-app"},
        # Standalone Tier-1: no Tier-0 uplink, no edge invented.
        {"id": "t1-iso", "display_name": "Tier-1-Isolated",
         "path": "/infra/tier-1s/t1-iso"},
    ],
    f"{INFRA}/tier-0s/t0-main/locale-services": [
        {"id": "default", "display_name": "default"},
    ],
    f"{INFRA}/tier-0s/t0-main/locale-services/default/interfaces": [
        {"id": "uplink1", "display_name": "uplink1", "type": "EXTERNAL",
         "segment_path": "/infra/segments/uplink-seg",
         "subnets": [{"ip_addresses": ["203.0.113.2"],
                      "prefix_len": 30}]},
    ],
    f"{INFRA}/tier-1s/t1-app/locale-services": [
        {"id": "default", "display_name": "default"},
    ],
    f"{INFRA}/tier-1s/t1-app/locale-services/default/interfaces": [],
    f"{INFRA}/tier-1s/t1-iso/locale-services": [],
    f"{INFRA}/segments": [
        {"id": "web-seg", "display_name": "web-seg",
         "connectivity_path": "/infra/tier-1s/t1-app",
         "transport_zone_path":
             "/infra/sites/default/enforcement-points/default/"
             "transport-zones/overlay-tz",
         "subnets": [{"gateway_address": "10.1.0.1/24"}],
         "path": "/infra/segments/web-seg"},
        {"id": "db-seg", "display_name": "db-seg",
         "connectivity_path": "/infra/tier-1s/t1-app",
         "subnets": [{"gateway_address": "10.2.0.1/24",
                      "network": "10.2.0.0/24"}],
         "path": "/infra/segments/db-seg"},
        {"id": "uplink-seg", "display_name": "uplink-seg",
         "vlan_ids": [100],
         "path": "/infra/segments/uplink-seg"},
    ],
    f"{INFRA}/domains": [
        {"id": "default", "display_name": "default"},
    ],
    f"{INFRA}/domains/default/groups": [
        {"id": "web", "display_name": "web",
         "expression": [{"resource_type": "Condition",
                         "key": "Tag", "operator": "EQUALS",
                         "value": "tier|web"}],
         "path": "/infra/domains/default/groups/web"},
        {"id": "db", "display_name": "db",
         "expression": [{"resource_type": "IPAddressExpression",
                         "ip_addresses": ["10.2.0.0/24"]}],
         "path": "/infra/domains/default/groups/db"},
    ],
    f"{INFRA}/domains/default/security-policies": [
        {"id": "app-policy", "display_name": "app-policy",
         "category": "Application", "stateful": True,
         "scope": ["/infra/domains/default/groups/web"],
         "path": "/infra/domains/default/security-policies/app-policy"},
    ],
    f"{INFRA}/domains/default/security-policies/app-policy/rules": [
        {"id": "web-to-db", "display_name": "web-to-db",
         "sequence_number": 10, "action": "ALLOW",
         "source_groups": ["/infra/domains/default/groups/web"],
         "destination_groups": ["/infra/domains/default/groups/db"],
         "services": ["/infra/services/HTTPS"],
         "direction": "IN_OUT", "disabled": False},
        {"id": "block-db", "display_name": "block-db",
         "sequence_number": 20, "action": "DROP",
         "source_groups": ["/infra/domains/default/groups/db"],
         "destination_groups": ["/infra/domains/default/groups/web"],
         "services": ["ANY"], "disabled": False},
        # Disabled ALLOW to a group the list did not return:
        # stub zone, but no dependency edge from a disabled rule.
        {"id": "old-rule", "display_name": "old-rule",
         "sequence_number": 30, "action": "ALLOW",
         "source_groups": ["/infra/domains/default/groups/web"],
         "destination_groups":
             ["/infra/domains/default/groups/cache"],
         "services": ["ANY"], "disabled": True},
    ],
    f"{INFRA}/lb-services": [
        {"id": "lb-svc", "display_name": "lb-svc",
         "connectivity_path": "/infra/tier-1s/t1-app",
         "enabled": True},
    ],
    f"{INFRA}/lb-pools": [
        {"id": "web-pool", "display_name": "web-pool",
         "algorithm": "ROUND_ROBIN",
         "members": [
             {"display_name": "web01", "ip_address": "10.1.0.11",
              "port": "443", "admin_state": "ENABLED"},
             {"display_name": "web02", "ip_address": "10.1.0.12",
              "port": "443", "admin_state": "DISABLED"},
         ]},
    ],
    f"{INFRA}/lb-virtual-servers": [
        {"id": "web-vs", "display_name": "web-vs",
         "ip_address": "10.1.0.100", "ports": ["443"],
         "pool_path": "/infra/lb-pools/web-pool",
         "lb_service_path": "/infra/lb-services/lb-svc",
         "enabled": True},
        # Pool referenced but not listed: stub, edge still present.
        {"id": "api-vs", "display_name": "api-vs",
         "ip_address": "10.1.0.101", "ports": ["8443"],
         "pool_path": "/infra/lb-pools/api-pool",
         "enabled": False},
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
    """Maps Policy API paths to canned results envelopes."""

    def __init__(self, status=200, paged=False, lb_status=200):
        self.calls = []
        self.status = status
        self.paged = paged
        self.lb_status = lb_status

    def get(self, url, params=None, auth=None, timeout=30, verify=True):
        self.calls.append((url, params or {}, auth))
        assert auth == ("auditor", "secret")
        path = urlparse(url).path
        if self.status != 200:
            return FakeResponse({}, status=self.status)
        if "/lb-" in path and self.lb_status != 200:
            return FakeResponse({}, status=self.lb_status)
        assert path in ROUTES, f"unexpected Policy API call: {url}"
        objects = ROUTES[path]
        if self.paged and path == f"{INFRA}/segments":
            if not (params or {}).get("cursor"):
                return FakeResponse({
                    "results": objects[:1],
                    "result_count": len(objects),
                    "cursor": "page2"})
            assert params["cursor"] == "page2"
            return FakeResponse({"results": objects[1:],
                                 "result_count": len(objects)})
        return FakeResponse({"results": objects,
                             "result_count": len(objects)})


def _config(**overrides):
    cfg = Config(nsx_url="https://nsx.example.com",
                 nsx_username="auditor", nsx_password="secret")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_nsx_builds_overlay_and_dfw_graph():
    session = FakeSession()
    topo = NSXConnector(session=session).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert len(by_id) == len(topo.nodes)  # no duplicate nodes

    # Gateways: Router + Firewall labels, Tier-1 depends on Tier-0.
    t0 = by_id["device:nsx/tier-0s/t0-main"]
    assert t0.label == "Router"
    assert "Firewall" in t0.all_labels()
    assert "NetworkDevice" in t0.all_labels()
    assert t0.props["hostname"] == "Tier-0-Main"
    assert ("device:nsx/tier-1s/t1-app", "DEPENDS_ON",
            "device:nsx/tier-0s/t0-main") in rels
    # Standalone Tier-1: no uplink edge invented.
    assert not any(r[0] == "device:nsx/tier-1s/t1-iso"
                   and r[1] == "DEPENDS_ON" for r in rels)

    # Gateway interface: attached to the uplink segment, with its IP.
    iface = "interface:nsx/tier-0s/t0-main/uplink1"
    assert ("device:nsx/tier-0s/t0-main", "HAS_INTERFACE",
            iface) in rels
    assert (iface, "CONNECTS_TO", "segment:uplink-seg") in rels
    assert (iface, "HAS_IP_ADDRESS", "ip:203.0.113.2") in rels

    # Segments: downlink to Tier-1, subnet prefix merges with IPAM ids.
    assert by_id["segment:web-seg"].label == "LogicalNetwork"
    assert ("segment:web-seg", "DEPENDS_ON",
            "device:nsx/tier-1s/t1-app") in rels
    assert by_id["prefix:10.1.0.0/24"].label == "IPPrefix"
    assert ("prefix:10.1.0.0/24", "PART_OF", "segment:web-seg") in rels
    assert ("prefix:10.2.0.0/24", "PART_OF", "segment:db-seg") in rels
    # VLAN-backed segment is a VLAN.
    assert by_id["segment:uplink-seg"].label == "VLAN"

    # Groups -> SecurityZone with criteria summarised.
    web = by_id["zone:nsx/default/web"]
    assert web.label == "SecurityZone"
    assert "Tag EQUALS tier|web" in web.props["description"]
    assert "10.2.0.0/24" in \
        by_id["zone:nsx/default/db"].props["description"]

    # DFW: policy applies to scope; ALLOW is a dependency edge,
    # DROP and disabled rules are not.
    policy = by_id["policy:nsx/default/app-policy"]
    assert policy.label == "FirewallPolicy"
    assert ("policy:nsx/default/app-policy", "APPLIES_TO",
            "zone:nsx/default/web") in rels
    rule = by_id["rule:nsx/default/app-policy/web-to-db"]
    assert rule.label == "FirewallRule"
    assert rule.props["action"] == "allow"
    assert ("rule:nsx/default/app-policy/web-to-db", "ENFORCED_BY",
            "policy:nsx/default/app-policy") in rels
    assert ("zone:nsx/default/web", "DEPENDS_ON",
            "zone:nsx/default/db") in rels
    assert by_id["rule:nsx/default/app-policy/block-db"] \
        .props["action"] == "deny"
    assert ("zone:nsx/default/db", "DEPENDS_ON",
            "zone:nsx/default/web") not in rels
    # Referenced-but-unlisted group: stub zone, no edge (disabled).
    assert "not returned" in \
        by_id["zone:nsx/default/cache"].props["description"]
    assert ("zone:nsx/default/web", "DEPENDS_ON",
            "zone:nsx/default/cache") not in rels
    assert "disabled (desired state)" in \
        by_id["rule:nsx/default/app-policy/old-rule"] \
        .props["description"]

    # LB: VIP -> pool -> members, VIP depends on its Tier-1.
    endpoint = by_id["endpoint:nsx/web-vs"]
    assert endpoint.label == "ServiceEndpoint"
    assert endpoint.props["ipAddressValue"] == "10.1.0.100"
    assert ("endpoint:nsx/web-vs", "DEPENDS_ON",
            "pool:nsx/web-pool") in rels
    assert ("endpoint:nsx/web-vs", "DEPENDS_ON",
            "device:nsx/tier-1s/t1-app") in rels
    assert by_id["pool:nsx/web-pool"].label == "ServerPool"
    assert ("server:nsx/web-pool/web01", "MEMBER_OF",
            "pool:nsx/web-pool") in rels
    member_iface = "interface:nsx/web-pool/web01:lb"
    assert (member_iface, "HAS_IP_ADDRESS", "ip:10.1.0.11") in rels
    # Disabled member/VS: desired state in text, never a status.
    assert "admin state DISABLED (desired state)" in \
        by_id["server:nsx/web-pool/web02"].props["description"]
    assert "disabled (desired state)" in \
        by_id["endpoint:nsx/api-vs"].props["description"]
    assert "not returned" in \
        by_id["pool:nsx/api-pool"].props["description"]
    assert ("endpoint:nsx/api-vs", "DEPENDS_ON",
            "pool:nsx/api-pool") in rels

    # Desired state only: no node carries an invented status.
    for node in topo.nodes:
        assert "status" not in node.props
        assert node.props["discoverySource"] == "VMware NSX Policy API"
        assert node.props["confidence"] == 0.9
        assert node.props["lastSeen"]


def test_nsx_pages_list_endpoints():
    topo = NSXConnector(session=FakeSession(paged=True)) \
        .discover(_config())
    segments = [n for n in topo.nodes if n.id.startswith("segment:")]
    assert len(segments) == 3


def test_nsx_lb_absent_is_tolerated():
    topo = NSXConnector(session=FakeSession(lb_status=404)) \
        .discover(_config())
    assert not any(n.id.startswith("endpoint:") for n in topo.nodes)
    assert any(n.id == "segment:web-seg" for n in topo.nodes)


def test_nsx_export_conforms_to_shacl():
    topo = NSXConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo),
                                 shacl_graph=shapes)
    assert conforms, text


def test_nsx_needs_credentials():
    with pytest.raises(ConnectorError, match="NSX_URL"):
        NSXConnector(session=FakeSession()).discover(Config())


def test_nsx_rejected_credentials():
    with pytest.raises(ConnectorError, match="401"):
        NSXConnector(session=FakeSession(status=401)).discover(
            _config())
