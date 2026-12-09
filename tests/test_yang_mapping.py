"""YANG/NMOP alignment tests: the mapping is real, not a doc.

Every term in docs/yang-mapping.yaml must exist in ontology.ttl, and
every entry must name a YANG module and path — or say explicitly that
there is none (the agent bridge layer has no YANG equivalent, and the
mapping says so rather than inventing one).
"""

from pathlib import Path

import rdflib
import yaml


def test_yang_mapping_terms_exist():
    mapping = yaml.safe_load(Path("docs/yang-mapping.yaml").read_text())
    onto = rdflib.Graph()
    onto.parse("ontology.ttl", format="turtle")
    terms = set()
    for subj in onto.subjects(
            rdflib.RDF.type, rdflib.URIRef(
                "http://www.w3.org/2002/07/owl#Class")):
        terms.add(str(subj).split("#")[-1])
    for subj in onto.subjects(
            rdflib.RDF.type, rdflib.URIRef(
                "http://www.w3.org/2002/07/owl#ObjectProperty")):
        terms.add(str(subj).split("#")[-1])
    for subj in onto.subjects(
            rdflib.RDF.type, rdflib.URIRef(
                "http://www.w3.org/2002/07/owl#DatatypeProperty")):
        terms.add(str(subj).split("#")[-1])

    assert len(mapping) >= 10
    for entry in mapping:
        term = entry["term"]
        assert term.startswith("net:"), entry
        assert term[4:] in terms, f"{term} not in ontology.ttl"
        if entry["yang"] is None:
            assert entry["path"] is None, entry
            assert entry["note"], entry
        else:
            assert entry["yang"] and entry["path"].startswith("/"), entry


def test_yang_mapping_covers_device_layer():
    mapping = yaml.safe_load(Path("docs/yang-mapping.yaml").read_text())
    by_term = {e["term"]: e for e in mapping}
    assert by_term["net:Interface"]["yang"] == "ietf-interfaces"
    assert by_term["net:BGPPeer"]["yang"] == "openconfig-bgp"
    assert by_term["net:ServiceDependency"]["yang"] is None
    assert by_term["net:NetworkPath"]["yang"] is None
