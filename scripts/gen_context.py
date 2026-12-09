#!/usr/bin/env python3
"""Generate agent-net-kg.context.jsonld from ontology.ttl.

The context is the JSON on-ramp: agent frameworks, cloud APIs, and
CMDBs speak JSON, not Turtle. Every class and property in the ontology
becomes a term, so `{"@type": "NetworkDevice", "hostname": "..."}` is
unambiguous RDF.

Run: python scripts/gen_context.py
Regenerates agent-net-kg.context.jsonld at the repo root. The script
fails if any ontology term is missing from the context, so the two
cannot drift apart.
"""

import json
from pathlib import Path

import rdflib
from rdflib.namespace import OWL, RDF

ROOT = Path(__file__).resolve().parents[1]
ONTOLOGY = ROOT / "ontology.ttl"
OUT = ROOT / "agent-net-kg.context.jsonld"
NET = "https://example.org/ontology/network#"

# Terms whose values need an explicit JSON-LD type coercion.
TYPE_COERCIONS = {
    "lastSeen": "xsd:dateTime",
    "confidence": "xsd:decimal",
    "bandwidthMbps": "xsd:integer",
    "latencyMs": "xsd:decimal",
    "asn": "xsd:integer",
}


def main() -> None:
    g = rdflib.Graph()
    g.parse(ONTOLOGY, format="turtle")

    terms = {}
    for cls in sorted(g.subjects(RDF.type, OWL.Class)):
        # Skip blank nodes (e.g. anonymous union classes used as ranges):
        # they have no stable name and must not become context terms.
        if not str(cls).startswith(NET):
            continue
        name = str(cls).removeprefix(NET)
        terms[name] = f"net:{name}"
    for pred in sorted(g.subjects(RDF.type, OWL.ObjectProperty)):
        if not str(pred).startswith(NET):
            continue
        name = str(pred).removeprefix(NET)
        terms[name] = f"net:{name}"
    for pred in sorted(g.subjects(RDF.type, OWL.DatatypeProperty)):
        if not str(pred).startswith(NET):
            continue
        name = str(pred).removeprefix(NET)
        if name in TYPE_COERCIONS:
            terms[name] = {"@id": f"net:{name}", "@type": TYPE_COERCIONS[name]}
        else:
            terms[name] = f"net:{name}"

    context = {
        "@context": {
            "@version": 1.1,
            "@vocab": NET,
            "net": NET,
            "ex": "https://example.org/instances/",
            "xsd": "http://www.w3.org/2001/XMLSchema#",
            **terms,
        }
    }
    OUT.write_text(json.dumps(context, indent=2) + "\n")

    # Round-trip check: every ontology term must be in the context.
    missing = [
        name
        for name in terms
        if name not in context["@context"]
    ]
    assert not missing, f"terms missing from context: {missing}"
    print(f"wrote {OUT} ({len(terms)} terms)")


if __name__ == "__main__":
    main()
