"""Cisco ACI connector tests: fake APIC REST transport, real shape."""

from urllib.parse import parse_qs, urlparse

import pytest
import rdflib
from pyshacl import validate

from kg_builder.config import Config
from kg_builder.connectors.aci import ACIConnector
from kg_builder.connectors.base import ConnectorError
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


def _obj(cls, children=None, **attrs):
    body = {"attributes": attrs}
    if children:
        body["children"] = children
    return {cls: body}


def _health(cur):
    return [{"healthInst": {"attributes": {"cur": str(cur)}}}]


CLASSES = {
    "fabricNode": [
        _obj("fabricNode", children=_health(100),
             dn="topology/pod-1/node-201", id="201", name="spine201",
             role="spine", fabricSt="in-service", adSt="on",
             model="N9K-C9336C-FX2", serial="FDO201",
             version="n9000-15.2(7f)", address="10.0.0.201"),
        _obj("fabricNode", children=_health(87),
             dn="topology/pod-1/node-101", id="101", name="leaf101",
             role="leaf", fabricSt="in-service", adSt="on",
             model="N9K-C93180YC-EX", serial="FDO101",
             version="n9000-15.2(7f)", address="10.0.0.101"),
        _obj("fabricNode", children=_health(0),
             dn="topology/pod-1/node-102", id="102", name="leaf102",
             role="leaf", fabricSt="out-of-service", adSt="on",
             model="N9K-C93180YC-EX", serial="FDO102",
             version="n9000-15.2(7f)", address="10.0.0.102"),
        _obj("fabricNode",
             dn="topology/pod-1/node-1", id="1", name="apic1",
             role="controller", fabricSt="in-service", adSt="on",
             model="APIC-SERVER-M3", serial="WZP001",
             version="5.2(7f)", address="10.0.0.1"),
    ],
    "fvTenant": [
        _obj("fvTenant", children=_health(92),
             dn="uni/tn-prod", name="prod", descr="production"),
    ],
    "fvAp": [
        _obj("fvAp", dn="uni/tn-prod/ap-shop", name="shop"),
    ],
    "fvAEPg": [
        _obj("fvAEPg", children=_health(100),
             dn="uni/tn-prod/ap-shop/epg-web", name="web",
             pcEnfPref="enforced"),
        _obj("fvAEPg", children=_health(75),
             dn="uni/tn-prod/ap-shop/epg-db", name="db"),
        _obj("fvAEPg", dn="uni/tn-prod/ap-shop/epg-cache", name="cache"),
    ],
    "fvCtx": [
        _obj("fvCtx", dn="uni/tn-prod/ctx-prod-vrf", name="prod-vrf"),
    ],
    "fvBD": [
        _obj("fvBD", dn="uni/tn-prod/BD-shop-bd", name="shop-bd",
             unicastRoute="yes"),
    ],
    "fvRsCtx": [
        _obj("fvRsCtx", dn="uni/tn-prod/BD-shop-bd/rsctx",
             tnFvCtxName="prod-vrf", tDn="uni/tn-prod/ctx-prod-vrf"),
    ],
    "fvRsBd": [
        _obj("fvRsBd", dn="uni/tn-prod/ap-shop/epg-web/rsbd",
             tnFvBDName="shop-bd", tDn="uni/tn-prod/BD-shop-bd"),
        _obj("fvRsBd", dn="uni/tn-prod/ap-shop/epg-db/rsbd",
             tnFvBDName="shop-bd", tDn="uni/tn-prod/BD-shop-bd"),
    ],
    "vzBrCP": [
        _obj("vzBrCP", dn="uni/tn-prod/brc-web-to-db",
             name="web-to-db", scope="context"),
    ],
    "fvRsConsumer": [
        _obj("fvRsConsumer",
             dn="uni/tn-prod/ap-shop/epg-web/rsconsumer-web-to-db",
             tnVzBrCPName="web-to-db", tDn="uni/tn-prod/brc-web-to-db"),
        # Contract not in the vzBrCP list, no tDn: stub policy.
        _obj("fvRsConsumer",
             dn="uni/tn-prod/ap-shop/epg-web/rsconsumer-web-to-cache",
             tnVzBrCPName="web-to-cache"),
    ],
    "fvRsProvider": [
        _obj("fvRsProvider",
             dn="uni/tn-prod/ap-shop/epg-db/rsprovider-web-to-db",
             tnVzBrCPName="web-to-db", tDn="uni/tn-prod/brc-web-to-db"),
        _obj("fvRsProvider",
             dn="uni/tn-prod/ap-shop/epg-cache/rsprovider-web-to-cache",
             tnVzBrCPName="web-to-cache",
             tDn="uni/tn-prod/brc-web-to-cache"),
    ],
    "fvCEp": [
        _obj("fvCEp",
             children=[
                 {"fvIp": {"attributes": {"addr": "10.2.0.11"}}},
                 {"fvRsCEpToPathEp": {"attributes": {
                     "tDn": "topology/pod-1/paths-101/pathep-[eth1/1]",
                     "encap": "vlan-101"}}},
             ],
             dn="uni/tn-prod/ap-shop/epg-web/cep-00:50:56:AA:BB:01",
             mac="00:50:56:AA:BB:01", ip="10.2.0.11",
             encap="vlan-101", lcC="learned"),
        _obj("fvCEp",
             children=[
                 {"fvIp": {"attributes": {"addr": "10.2.0.21"}}},
                 {"fvRsCEpToPathEp": {"attributes": {
                     "tDn": "topology/pod-1/paths-102/pathep-[eth1/2]"}}},
             ],
             dn="uni/tn-prod/ap-shop/epg-db/cep-00:50:56:AA:BB:02",
             mac="00:50:56:AA:BB:02", ip="0.0.0.0", lcC="learned"),
        # MAC-only endpoint: no IP anywhere, none invented.
        _obj("fvCEp",
             dn="uni/tn-prod/ap-shop/epg-cache/cep-00:50:56:AA:BB:03",
             mac="00:50:56:AA:BB:03", ip="0.0.0.0", lcC="learned"),
    ],
}


class FakeSession:
    """Maps APIC class queries to canned imdata envelopes."""

    def __init__(self, login_status=200, paged=False):
        self.calls = []
        self.login_status = login_status
        self.paged = paged

    def post(self, url, json=None, headers=None, timeout=30, verify=True):
        self.calls.append(("POST", url, json))
        if url.endswith("/api/aaaLogout.json"):
            return FakeResponse({"imdata": []})
        assert url.endswith("/api/aaaLogin.json")
        if self.login_status != 200:
            return FakeResponse({}, status=self.login_status)
        assert json["aaaUser"]["attributes"]["name"] == "ro-user"
        return FakeResponse({"imdata": [{"aaaLogin": {"attributes": {
            "token": "fake-token", "refreshTimeoutSeconds": "600"}}}]},
            )

    def get(self, url, headers=None, timeout=30, verify=True):
        self.calls.append(("GET", url, headers or {}))
        assert (headers or {}).get("Cookie") == "APIC-cookie=fake-token"
        parsed = urlparse(url)
        cls = parsed.path.rsplit("/", 1)[-1].removesuffix(".json")
        assert cls in CLASSES, f"unexpected class query: {url}"
        objects = CLASSES[cls]
        if self.paged and cls == "fabricNode":
            page = int(parse_qs(parsed.query)["page"][0])
            objects = objects[page:page + 1]
            return FakeResponse({
                "totalCount": str(len(CLASSES[cls])),
                "imdata": objects})
        return FakeResponse({"totalCount": str(len(objects)),
                             "imdata": objects})


def _config(**overrides):
    cfg = Config(apic_url="https://apic.example.com",
                 apic_username="ro-user", apic_password="pw")
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_aci_builds_fabric_and_policy_graph():
    session = FakeSession()
    topo = ACIConnector(session=session).discover(_config())
    by_id = {n.id: n for n in topo.nodes}
    rels = {(r.start_id, r.type, r.end_id) for r in topo.rels}
    assert len(by_id) == len(topo.nodes)  # no duplicate nodes

    # Fabric: roles, labels, honest status from fabricSt + health.
    spine = by_id["device:spine201"]
    assert spine.label == "CoreSwitch"
    assert "NetworkDevice" in spine.all_labels()
    assert spine.props["status"] == "up"
    assert spine.props["serialNumber"] == "FDO201"
    leaf = by_id["device:leaf101"]
    assert leaf.label == "AccessSwitch"
    # In-service but health 87: degraded, never up.
    assert leaf.props["status"] == "degraded"
    assert "health 87/100" in leaf.props["description"]
    assert by_id["device:leaf102"].props["status"] == "down"
    apic = by_id["device:apic1"]
    assert apic.label == "NetworkDevice"
    assert apic.props["status"] == "up"  # in-service, no health

    # Logical layer: tenant -> AP -> EPG, EPG -> BD -> VRF.
    assert by_id["tenant:prod"].label == "LogicalNetwork"
    assert "health 92/100" in by_id["tenant:prod"].props["description"]
    assert ("app:prod/shop", "PART_OF", "tenant:prod") in rels
    web = by_id["zone:prod/shop/web"]
    assert web.label == "SecurityZone"
    assert "status" not in web.props  # zones carry health in text
    assert ("zone:prod/shop/web", "PART_OF", "app:prod/shop") in rels
    assert ("zone:prod/shop/web", "DEPENDS_ON", "bd:prod/shop-bd") in rels
    assert ("bd:prod/shop-bd", "MEMBER_OF", "vrf:prod/prod-vrf") in rels
    assert by_id["vrf:prod/prod-vrf"].label == "VRF"

    # Contracts: consumer depends on provider; policy applies to both.
    assert ("zone:prod/shop/web", "DEPENDS_ON",
            "zone:prod/shop/db") in rels
    assert ("policy:prod/web-to-db", "APPLIES_TO",
            "zone:prod/shop/web") in rels
    assert ("policy:prod/web-to-db", "APPLIES_TO",
            "zone:prod/shop/db") in rels
    assert by_id["policy:prod/web-to-db"].label == "FirewallPolicy"
    # Referenced but unlisted contract: stub, edge still present.
    stub = by_id["policy:prod/web-to-cache"]
    assert "not returned" in stub.props["description"]
    assert ("zone:prod/shop/web", "DEPENDS_ON",
            "zone:prod/shop/cache") in rels

    # Endpoints: server + interface + IP, member of EPG, leaf port.
    server = by_id["server:prod/shop/web/00:50:56:aa:bb:01"]
    assert server.label == "Server"
    assert "status" not in server.props  # learned is not up
    assert ("server:prod/shop/web/00:50:56:aa:bb:01", "MEMBER_OF",
            "zone:prod/shop/web") in rels
    iface = "interface:prod/shop/web/00:50:56:aa:bb:01:aci"
    assert (iface, "HAS_IP_ADDRESS", "ip:10.2.0.11") in rels
    assert (iface, "CONNECTS_TO", "interface:leaf101:eth1/1") in rels
    assert ("device:leaf101", "HAS_INTERFACE",
            "interface:leaf101:eth1/1") in rels
    # IP only in the fvIp child still lands.
    db_iface = "interface:prod/shop/db/00:50:56:aa:bb:02:aci"
    assert (db_iface, "HAS_IP_ADDRESS", "ip:10.2.0.21") in rels
    # MAC-only endpoint: no IPAddress node invented.
    assert "ip:0.0.0.0" not in by_id
    cache_iface = "interface:prod/shop/cache/00:50:56:aa:bb:03:aci"
    assert not any(r[0] == cache_iface and r[1] == "HAS_IP_ADDRESS"
                   for r in rels)

    for node in topo.nodes:
        assert node.props["discoverySource"] == "Cisco APIC REST"
        assert node.props["confidence"] == 0.95
        assert node.props["lastSeen"]
    # Login first, read-only GETs, logout last.
    assert session.calls[0][1].endswith("/api/aaaLogin.json")
    assert all(c[0] == "GET" for c in session.calls[1:-1])
    assert session.calls[-1][1].endswith("/api/aaaLogout.json")


def test_aci_pages_class_queries():
    session = FakeSession(paged=True)
    topo = ACIConnector(session=session).discover(_config())
    devices = [n for n in topo.nodes if n.id.startswith("device:")]
    assert len(devices) == 4


def test_aci_export_conforms_to_shacl():
    topo = ACIConnector(session=FakeSession()).discover(_config())
    shapes = rdflib.Graph()
    shapes.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")
    conforms, _, text = validate(export_topology(topo), shacl_graph=shapes)
    assert conforms, text


def test_aci_needs_credentials():
    with pytest.raises(ConnectorError, match="APIC_URL"):
        ACIConnector(session=FakeSession()).discover(Config())


def test_aci_rejected_credentials():
    with pytest.raises(ConnectorError, match="401"):
        ACIConnector(session=FakeSession(login_status=401)).discover(
            _config())
