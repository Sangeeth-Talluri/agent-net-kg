"""SPARQL playground tests: every .rq file parses, and the two key
queries return the right answers against the sample graph."""

from pathlib import Path

import rdflib
from rdflib.plugins.sparql import prepareQuery

ROOT = Path(__file__).resolve().parents[1]
QUERIES = ROOT / "sparql" / "queries"


def _graph():
    g = rdflib.Graph()
    g.parse(ROOT / "ontology.ttl", format="turtle")
    g.parse(ROOT / "sample-instances.ttl", format="turtle")
    return g


def _local(uri):
    return str(uri).split("/")[-1]


def test_all_queries_parse():
    files = sorted(QUERIES.glob("*.rq"))
    assert len(files) == 12
    for path in files:
        prepareQuery(path.read_text())  # raises on a syntax error


def test_blast_radius_sparql():
    g = _graph()
    rows = list(g.query((QUERIES / "01-blast-radius.rq").read_text()))
    services = {_local(r[0]) for r in rows}
    things = {_local(r[1]) for r in rows}
    assert services == {"CheckoutService"}
    assert {"checkout-api", "payment-api", "vpc-prod"} <= things


def test_bridge_sparql():
    g = _graph()
    rows = list(g.query((QUERIES / "02b-bridge.rq").read_text()))
    elements = {_local(r[1]) for r in rows}
    assert elements == {"circuit-101-ispA", "cloud-rtr-aws", "dx-ash-10g",
                        "eqx-router-01", "fw-101", "sdwan-101"}


def test_spof_sparql_empty_on_acme():
    # Acme has no single-WAN site: Branch101 has two circuits, the
    # rest have none. The campus dataset is the SPOF case.
    g = _graph()
    rows = list(g.query((QUERIES / "03-spof-sites.rq").read_text()))
    assert rows == []
