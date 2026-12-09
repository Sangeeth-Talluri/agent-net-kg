"""Campus dataset tests: the second dataset, its connector, and its
ground-truth single point of failure."""

from pathlib import Path

import rdflib
from pyshacl import validate

from kg_builder import queries as q
from kg_builder.config import Config
from kg_builder.connectors.campus import CampusConnector
from kg_builder.discovery import run_discovery
from kg_builder.export import export_topology
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore

SHAPES = rdflib.Graph()
SHAPES.parse("shapes/agent-net-kg.shacl.ttl", format="turtle")


def _campus_store():
    cfg = Config(backend="memory", connectors=["campus"])
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def test_campus_ttl_conforms():
    data = rdflib.Graph()
    data.parse("sample-instances-campus.ttl", format="turtle")
    conforms, _, text = validate(data, shacl_graph=SHAPES)
    assert conforms, text


def test_campus_connector_export_conforms():
    topo = CampusConnector().discover(Config())
    conforms, _, text = validate(export_topology(topo), shacl_graph=SHAPES)
    assert conforms, text


def test_campus_spof_is_ground_truth():
    store = _campus_store()
    spof = q.single_points_of_failure(store)
    assert spof == [{"site": "site:NorthCampus", "circuits": 1}]


def test_campus_blast_radius_reaches_the_service():
    store = _campus_store()
    radius = q.blast_radius(store, "link:campus-circuit")
    assert "svc:CampusWifi" in radius["services"]
    assert "device:campus-rtr" in radius["things"]


def test_campus_spof_sparql():
    g = rdflib.Graph()
    g.parse("sample-instances-campus.ttl", format="turtle")
    sparql = Path("sparql/queries/03-spof-sites.rq").read_text()
    rows = [(str(r[0]).split("/")[-1], int(r[1])) for r in g.query(sparql)]
    assert rows == [("NorthCampus", 1)]
