"""SHACL validation: the sample data and the demo connector's export
must both conform; the broken fixture must not."""

from pathlib import Path

import rdflib
from pyshacl import validate
from rdflib.namespace import RDF

from kg_builder.config import Config
from kg_builder.connectors.demo import DemoConnector
from kg_builder.export import EX, NET, PROP_MAP, _rel_name, export_topology

ROOT = Path(__file__).resolve().parents[1]

SHAPES = rdflib.Graph()
SHAPES.parse(ROOT / "shapes" / "agent-net-kg.shacl.ttl", format="turtle")


def _conforms(graph):
    conforms, _, _ = validate(graph, shacl_graph=SHAPES)
    return conforms


def test_sample_instances_conform():
    data = rdflib.Graph()
    data.parse(ROOT / "sample-instances.ttl", format="turtle")
    assert _conforms(data)


def test_demo_export_conforms():
    topo = DemoConnector().discover(Config())
    assert _conforms(export_topology(topo))


def test_broken_fixture_fails():
    data = rdflib.Graph()
    data.parse(ROOT / "tests" / "fixtures" / "broken-instances.ttl", format="turtle")
    conforms, _, text = validate(data, shacl_graph=SHAPES)
    assert not conforms
    for bad in ("bad-device", "bad-link", "bad-dep"):
        assert bad in text


def test_export_roundtrip_counts():
    topo = DemoConnector().discover(Config())
    g = export_topology(topo)
    subjects = {s for s in g.subjects(RDF.type, None)}
    assert subjects == {EX[n.id.split(":", 1)[1]] for n in topo.nodes}
    for rel in topo.rels:
        triple = (
            EX[rel.start_id.split(":", 1)[1]],
            NET[_rel_name(rel.type)],
            EX[rel.end_id.split(":", 1)[1]],
        )
        assert triple in g
    expected = (
        sum(len(n.all_labels()) for n in topo.nodes)
        + sum(len([k for k in n.props if k in PROP_MAP]) for n in topo.nodes)
        + len(topo.rels)
    )
    assert len(g) == expected
