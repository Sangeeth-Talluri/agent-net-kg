#!/usr/bin/env python3
"""Generate the LinkML schema (linkml/schema.yaml) from ontology.ttl.

The ontology is the source of truth; this script derives a LinkML
view of it so the project gets LinkML's generators (JSON Schema,
JSON-LD context, Pydantic, docs) without maintaining a second copy of
the model by hand. CI regenerates it and diffs, so the two cannot drift.

Mapping:
- every named class in the net: namespace -> a LinkML class, with
  is_a from rdfs:subClassOf and description from rdfs:comment.
- every object/datatype property -> a top-level slot, with range from
  rdfs:range (unions become any_of) and description from rdfs:comment.
- a class lists the slots whose rdfs:domain names it, so the schema
  says which properties apply where.
- cardinality from the SHACL shapes (shapes/agent-net-kg.shacl.ttl):
  fromService / toService / hasNetworkPath are exactly one (so
  multivalued: false, required: true on ServiceDependency); hostname
  is required on NetworkDevice; status is required on Link and
  BGPPeer; verificationQuery is required on Hypothesis; consistsOf is
  required (and multivalued) on NetworkPath.

Run: python scripts/gen_linkml_schema.py
"""

from __future__ import annotations

import rdflib
import yaml

NET = rdflib.Namespace("https://example.org/ontology/network#")
OWL = rdflib.Namespace("http://www.w3.org/2002/07/owl#")
RDFS = rdflib.Namespace("http://www.w3.org/2000/01/rdf-schema#")
XSD = rdflib.Namespace("http://www.w3.org/2001/XMLSchema#")
DCT = rdflib.Namespace("http://purl.org/dc/terms/")

XSD_TO_LINKML = {
    str(XSD.string): "string",
    str(XSD.integer): "integer",
    str(XSD.decimal): "decimal",
    str(XSD.dateTime): "datetime",
    str(XSD.boolean): "boolean",
    str(XSD.anyURI): "uri",
}

# (class, slot) pairs the SHACL shapes require (sh:minCount 1).
REQUIRED = {
    ("NetworkDevice", "hostname"),
    ("Link", "status"),
    ("ServiceDependency", "fromService"),
    ("ServiceDependency", "toService"),
    ("ServiceDependency", "hasNetworkPath"),
    ("NetworkPath", "consistsOf"),
    ("BGPPeer", "status"),
    ("Hypothesis", "verificationQuery"),
}

# Slots that are exactly one (SHACL sh:maxCount 1 / exactly-one).
SINGLE_VALUED = {"fromService", "toService", "hasNetworkPath"}


def _name(uri) -> str:
    return str(uri).split("#")[-1]


def _comment(graph, uri) -> str | None:
    for comment in graph.objects(uri, RDFS.comment):
        return str(comment).strip()
    return None


def _range(graph, prop):
    """A LinkML range for a property: a class name, an XSD-derived
    type, or an any_of list for union ranges."""
    ranges = list(graph.objects(prop, RDFS.range))
    if not ranges:
        return None
    if len(ranges) == 1 and isinstance(ranges[0], rdflib.URIRef):
        uri = str(ranges[0])
        if uri.startswith(str(XSD)):
            return XSD_TO_LINKML.get(uri, "string")
        return _name(ranges[0])
    # Union range (an anonymous owl:unionOf collection). LinkML's
    # any_of needs a list of slot expressions (each with a range),
    # not bare class names.
    members = []
    for r in ranges:
        if isinstance(r, rdflib.BNode):
            for union in graph.objects(r, OWL.unionOf):
                members.extend(_name(m) for m in rdflib.collection.Collection(graph, union))
    return ({"any_of": [{"range": m} for m in sorted(set(members))]}
            if members else None)


def _domain_classes(graph, prop):
    """The classes a property's rdfs:domain names (union aware)."""
    classes = []
    for domain in graph.objects(prop, RDFS.domain):
        if isinstance(domain, rdflib.URIRef):
            classes.append(_name(domain))
        elif isinstance(domain, rdflib.BNode):
            for union in graph.objects(domain, OWL.unionOf):
                classes.extend(_name(m)
                               for m in rdflib.collection.Collection(graph, union))
    return sorted(set(classes))


def build_schema() -> dict:
    graph = rdflib.Graph()
    graph.parse("ontology.ttl", format="turtle")
    version = None
    for ver in graph.objects(None, OWL.versionInfo):
        version = str(ver)

    classes = {}
    for cls in sorted(graph.subjects(rdflib.RDF.type, OWL.Class),
                      key=_name):
        if isinstance(cls, rdflib.BNode):
            continue  # anonymous union class, not a real class
        name = _name(cls)
        if not name or not str(cls).startswith(str(NET)):
            continue
        parents = [_name(p) for p in graph.objects(cls, RDFS.subClassOf)
                   if isinstance(p, rdflib.URIRef)]
        entry = {}
        if parents:
            entry["is_a"] = parents[0]
        comment = _comment(graph, cls)
        if comment:
            entry["description"] = comment
        classes[name] = entry

    slots = {}
    slot_domains = {}
    for prop in sorted(
            list(graph.subjects(rdflib.RDF.type, OWL.ObjectProperty))
            + list(graph.subjects(rdflib.RDF.type, OWL.DatatypeProperty)),
            key=_name):
        if isinstance(prop, rdflib.BNode):
            continue
        name = _name(prop)
        if not str(prop).startswith(str(NET)):
            continue
        is_object = (prop, rdflib.RDF.type, OWL.ObjectProperty) in graph
        entry = {}
        rng = _range(graph, prop)
        if isinstance(rng, dict):
            entry.update(rng)
        elif rng:
            entry["range"] = rng
        entry["multivalued"] = is_object and name not in SINGLE_VALUED
        comment = _comment(graph, prop)
        if comment:
            entry["description"] = comment
        slots[name] = entry
        slot_domains[name] = _domain_classes(graph, prop)

    # Each class lists the slots whose domain names it, with the
    # SHACL-required ones marked required.
    for name, entry in classes.items():
        applicable = sorted(
            slot for slot, domains in slot_domains.items()
            if name in domains)
        if not applicable:
            continue
        usage = {}
        for slot in applicable:
            if (name, slot) in REQUIRED:
                usage[slot] = {"required": True}
        entry["slots"] = applicable
        if usage:
            entry["slot_usage"] = usage

    return {
        "id": "https://example.org/ontology/network",
        "name": "agent-net-kg",
        "title": "Network Topology Ontology for Agent-Driven Troubleshooting",
        "description": ("The ontology for agent-net-kg, as a LinkML "
                        "schema. Generated from ontology.ttl by "
                        "scripts/gen_linkml_schema.py — do not edit by hand."),
        "version": version or "0.3.0",
        "license": "https://opensource.org/licenses/MIT",
        "imports": ["linkml:types"],
        "prefixes": {
            "net": "https://example.org/ontology/network#",
            "ex": "https://example.org/instances/",
            "xsd": "http://www.w3.org/2001/XMLSchema#",
            "dct": "http://purl.org/dc/terms/",
            "owl": "http://www.w3.org/2002/07/owl#",
            "linkml": "https://w3id.org/linkml/",
        },
        "default_range": "string",
        "classes": classes,
        "slots": slots,
    }


def main() -> None:
    schema = build_schema()
    with open("linkml/schema.yaml", "w") as handle:
        handle.write("# Generated by scripts/gen_linkml_schema.py from "
                     "ontology.ttl. Do not edit by hand.\n")
        yaml.safe_dump(schema, handle, sort_keys=False,
                       allow_unicode=True, width=100)
    print(f"wrote linkml/schema.yaml "
          f"({len(schema['classes'])} classes, {len(schema['slots'])} slots)")


if __name__ == "__main__":
    main()
