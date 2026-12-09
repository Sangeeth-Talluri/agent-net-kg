"""Normalized topology model.

Connectors discover the real world and return a Topology made of Nodes
and Rels. The loader writes it to the graph idempotently. Node ids are
globally unique and namespaced by type (``device:sdwan-101``,
``link:dx-ash-10g``) so relationships can MATCH on id alone, and so the
same id means the same thing in every connector.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Node:
    label: str  # ontology class, e.g. "Device", "Site", "ServiceDependency"
    id: str  # globally unique, namespaced: "device:sdwan-101"
    props: dict = field(default_factory=dict)
    # Extra labels, e.g. a BranchOffice is also a Site, an SDWANEdge is
    # also a NetworkDevice. The loader MERGEs all of them, so queries on
    # the generic label match the specific nodes.
    labels: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.props.setdefault("id", self.id)

    def all_labels(self) -> list[str]:
        return [self.label] + [l for l in self.labels if l != self.label]


@dataclass
class Rel:
    type: str  # e.g. "DEPENDS_ON", "CONNECTS_TO", "HAS_NETWORK_PATH"
    start_id: str
    end_id: str
    props: dict = field(default_factory=dict)


@dataclass
class Topology:
    nodes: list[Node] = field(default_factory=list)
    rels: list[Rel] = field(default_factory=list)

    def add_node(
        self, label: str, id: str, labels: list[str] | None = None, **props
    ) -> Node:
        node = Node(label=label, id=id, props=dict(props),
                    labels=list(labels or []))
        self.nodes.append(node)
        return node

    def add_rel(self, type: str, start_id: str, end_id: str, **props) -> Rel:
        rel = Rel(type=type, start_id=start_id, end_id=end_id, props=dict(props))
        self.rels.append(rel)
        return rel

    def merge(self, other: Topology) -> None:
        """Merge another topology, deduplicating nodes by (label, id)
        and relationships by (type, start, end)."""
        seen_nodes = {(n.label, n.id) for n in self.nodes}
        for node in other.nodes:
            if (node.label, node.id) not in seen_nodes:
                self.nodes.append(node)
                seen_nodes.add((node.label, node.id))
        seen_rels = {(r.type, r.start_id, r.end_id) for r in self.rels}
        for rel in other.rels:
            if (rel.type, rel.start_id, rel.end_id) not in seen_rels:
                self.rels.append(rel)
                seen_rels.add((rel.type, rel.start_id, rel.end_id))

    def node_ids(self) -> set[str]:
        return {n.id for n in self.nodes}
