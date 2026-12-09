"""LinkML tests: the generated schema is a faithful view of the
ontology, and the generated JSON Schema / JSON-LD context are in
sync with the files in the repo.

Skipped when linkml is not installed (it is a heavy optional
dependency): ``pip install -e ".[linkml]"``. CI runs this job.
"""

import json
from pathlib import Path

import pytest

linkml_runtime = pytest.importorskip("linkml_runtime")

import rdflib
import yaml
from linkml_runtime import SchemaView

import scripts.gen_linkml_schema as gen

NET = "https://example.org/ontology/network#"


def _ontology_terms():
    graph = rdflib.Graph()
    graph.parse("ontology.ttl", format="turtle")
    OWL = rdflib.Namespace("http://www.w3.org/2002/07/owl#")
    classes = set()
    for cls in graph.subjects(rdflib.RDF.type, OWL.Class):
        if isinstance(cls, rdflib.BNode):
            continue
        if str(cls).startswith(NET):
            classes.add(str(cls).split("#")[-1])
    props = set()
    for kind in (OWL.ObjectProperty, OWL.DatatypeProperty):
        for prop in graph.subjects(rdflib.RDF.type, kind):
            if str(prop).startswith(NET):
                props.add(str(prop).split("#")[-1])
    return classes, props


def test_linkml_schema_covers_ontology():
    classes, props = _ontology_terms()
    view = SchemaView("linkml/schema.yaml")
    assert set(view.all_classes()) == classes
    assert set(view.all_slots()) == props


def test_linkml_schema_is_in_sync():
    generated = gen.build_schema()
    on_disk = yaml.safe_load(Path("linkml/schema.yaml").read_text())
    assert generated == on_disk


def test_linkml_json_schema_is_valid():
    schema = json.loads(Path("linkml/schema.json").read_text())
    classes, _ = _ontology_terms()
    assert set(schema["$defs"]) == classes


def test_linkml_context_covers_hand_context():
    linkml_ctx = json.loads(
        Path("linkml/context.jsonld").read_text())["@context"]
    hand_ctx = json.loads(
        Path("agent-net-kg.context.jsonld").read_text())["@context"]
    hand_terms = {k for k in hand_ctx if not k.startswith("@")}
    linkml_terms = {k for k in linkml_ctx if not k.startswith("@")}
    assert hand_terms <= linkml_terms
