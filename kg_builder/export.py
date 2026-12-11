"""Export a normalized Topology to RDF (Turtle) using the ontology.

This is what makes live connector output validatable: the same SHACL
shapes that gate ``sample-instances.ttl`` also gate what the connectors
discovered. It also feeds the SPARQL playground — load the exported
Turtle into Fuseki/QLever and the 10 SPARQL queries run as-is.

Node ids are namespaced (``device:sdwan-101``) — the part after ``:``
is the instance name. Node labels become ``rdf:type``, including the
extra labels (a CoreRouter is also a Router and a NetworkDevice),
which is what makes ``?d a net:NetworkDevice`` work without a reasoner.
"""

from __future__ import annotations

from decimal import Decimal

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from .model import Topology

NET = Namespace("https://example.org/ontology/network#")
EX = Namespace("https://example.org/instances/")

# Relationship types (SCREAMING_SNAKE in the model) -> ontology properties.
# The mechanical camelCase rule covers everything except acronyms.
REL_OVERRIDES = {
    "HAS_BGP_SESSION": "hasBGPSession",
    "HAS_BGP_PEER": "hasBGPPeer",
}

# Node properties -> ontology data properties. Unknown properties are
# dropped: the export only emits what the ontology defines.
PROP_MAP = {
    "status": NET.status,
    "hostname": NET.hostname,
    "model": NET.model,
    "vendorName": NET.vendorName,
    "serialNumber": NET.serialNumber,
    "firmwareVersion": NET.firmwareVersion,
    "ipAddressValue": NET.ipAddressValue,
    "bandwidthMbps": NET.bandwidthMbps,
    "speedMbps": NET.speedMbps,
    "mtu": NET.mtu,
    "latencyMs": NET.latencyMs,
    "circuitId": NET.circuitId,
    "cidr": NET.cidr,
    "asn": NET.asn,
    "rank": NET.rank,
    "cone": NET.cone,
    "destination": NET.destination,
    "nextHop": NET.nextHop,
    "timestamp": NET.timestamp,
    "type": NET.type,
    "asPath": NET.asPath,
    "prefixes": NET.prefixes,
    "metric": NET.metric,
    "action": NET.action,
    "sourceTranslation": NET.sourceTranslation,
    "destinationTranslation": NET.destinationTranslation,
    "name": NET.name,
    "description": NET.description,
    "platformType": NET.platformType,
    "storeNumber": NET.storeNumber,
    "confidence": NET.confidence,
    "discoverySource": NET.discoverySource,
    "lastSeen": NET.lastSeen,
    "verificationQuery": NET.verificationQuery,
    "slaTier": NET.slaTier,
}


def _rel_name(rel_type: str) -> str:
    if rel_type in REL_OVERRIDES:
        return REL_OVERRIDES[rel_type]
    parts = rel_type.lower().split("_")
    return parts[0] + "".join(p.title() for p in parts[1:])


def _local(node_id: str) -> str:
    return node_id.split(":", 1)[1] if ":" in node_id else node_id


def _literal(key: str, value) -> Literal:
    if key == "lastSeen":
        return Literal(str(value), datatype=XSD.dateTime)
    if isinstance(value, bool):
        return Literal(value)
    if isinstance(value, int):
        return Literal(value, datatype=XSD.integer)
    if isinstance(value, float):
        # Decimal(str(...)): a float-derived decimal literal fails
        # pyshacl's xsd:decimal datatype check; a real Decimal passes.
        return Literal(Decimal(str(value)), datatype=XSD.decimal)
    return Literal(str(value))


def export_topology(topology: Topology) -> Graph:
    """Convert a Topology to an rdflib Graph in the ontology's terms."""
    g = Graph()
    g.bind("net", NET)
    g.bind("ex", EX)
    for node in topology.nodes:
        subj = EX[_local(node.id)]
        for label in node.all_labels():
            g.add((subj, RDF.type, NET[label]))
        for key, value in node.props.items():
            if key == "id":
                continue
            pred = PROP_MAP.get(key)
            if pred is None:
                continue
            g.add((subj, pred, _literal(key, value)))
    for rel in topology.rels:
        g.add(
            (
                EX[_local(rel.start_id)],
                NET[_rel_name(rel.type)],
                EX[_local(rel.end_id)],
            )
        )
    return g


def export_turtle(topology: Topology) -> str:
    """Serialize a Topology as Turtle text."""
    return export_topology(topology).serialize(format="turtle")


def node_uri(node_id: str) -> URIRef:
    return EX[_local(node_id)]
