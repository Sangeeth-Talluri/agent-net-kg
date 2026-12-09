"""Data-center dataset tests: the third dataset, its connector, and
its ground truth."""

from pathlib import Path

import rdflib
from pyshacl import validate

from kg_builder import queries as q
from kg_builder.config import Config
from kg_builder.connectors.datacenter import DataCenterConnector
from kg_builder.discovery import run_discovery
from kg_builder.export import export_topology
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore

SHAPES = rdflib.Graph()
SHAPES.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")


def _datacenter_store():
    cfg = Config(backend="memory", connectors=["datacenter"])
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def test_datacenter_ttl_conforms():
    data = rdflib.Graph()
    data.parse("sample-instances-datacenter.ttl", format="turtle")
    conforms, _, text = validate(data, shacl_graph=SHAPES)
    assert conforms, text


def test_datacenter_connector_export_conforms():
    topo = DataCenterConnector().discover(Config())
    conforms, _, text = validate(export_topology(topo), shacl_graph=SHAPES)
    assert conforms, text


def test_datacenter_spof_is_branch201():
    store = _datacenter_store()
    assert q.single_points_of_failure(store) == [
        {"site": "site:Branch201", "circuits": 1}]


def test_datacenter_blast_radius_reaches_order_service():
    store = _datacenter_store()
    radius = q.blast_radius(store, "link:mpls-dc")
    assert "svc:OrderService" in radius["services"]
    assert "device:rtr-dc" in radius["things"]


def test_datacenter_bridge_path():
    store = _datacenter_store()
    elements = [r["element"] for r in
                q.bridge_path(store, "dep:dep-order-inventory")]
    assert elements == ["device:leaf-02", "device:spine-01",
                        "device:rtr-dc", "link:mpls-dc"]


def test_datacenter_bgp_flap():
    store = _datacenter_store()
    flaps = q.bgp_flaps(store)
    assert len(flaps) == 1
    assert flaps[0]["peer"] == "bgp:bgp-mpls-b201"
    assert flaps[0]["prefix"] == "prefix:10.201.0.0/16"


def test_datacenter_spof_sparql():
    g = rdflib.Graph()
    g.parse("sample-instances-datacenter.ttl", format="turtle")
    sparql = Path("sparql/queries/03-spof-sites.rq").read_text()
    rows = [(str(r[0]).split("/")[-1], int(r[1])) for r in g.query(sparql)]
    assert rows == [("Branch201", 1)]
