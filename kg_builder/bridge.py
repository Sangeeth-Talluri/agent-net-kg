"""Bridge builder: join the service graph to the network graph.

Connectors bring two halves: the service graph (service nodes and
``dependsOn`` relationships, from Backstage, ServiceNow CMDB, or a
custom KG) and the network graph (devices and links, from NetBox,
Suzieq, Meraki, ...). This step runs after discovery, on the merged
topology, and materializes the agent bridge layer for every dependency
it can actually join:

- ``ServiceDependency`` (``dep:<from>-<to>``) with ``fromService`` /
  ``toService``,
- ``NetworkPath`` (``path:<from>-<to>``) with ``hasNetworkPath`` from
  the dependency, ``carriesTrafficFor`` back to it, and ``consistsOf``
  to each device and link on the path.

A dependency is joined only when both services have a resolvable
hosting device (a ServiceEndpoint with ``endpointHostedOn`` a device,
or a ``runsOn`` to a device) and a path exists between those devices
through network-layer nodes. Anything else keeps its plain
``dependsOn`` relationship: the dependency is known, the path is not,
and the graph says so instead of inventing a path. Dependencies that
already have a ServiceDependency (the demo and data-center datasets
build their own) are skipped.
"""

from __future__ import annotations

from collections import deque

from .model import Topology

# Labels that count as network-layer elements (devices and links).
# A node qualifies if its label or any extra label is in this set.
_NETWORK_LABELS = {
    "NetworkDevice", "Router", "Switch", "Firewall", "LoadBalancer",
    "AccessPoint", "EdgeRouter", "CoreSwitch", "AccessSwitch",
    "Server", "Link", "CloudInterconnect", "InternetCircuit",
    "MPLSLink", "PhysicalLink", "Interface",
}

_SERVICE_LABELS = {
    "BusinessService", "BusinessApplication", "APIService",
    "WebApplication", "Database",
}


def _labels(node) -> set[str]:
    return {node.label, *(node.labels or [])}


def _is_network(node) -> bool:
    return bool(_labels(node) & _NETWORK_LABELS)


def _is_service(node) -> bool:
    return bool(_labels(node) & _SERVICE_LABELS)


def _host_device(topo: Topology, service_id: str) -> str | None:
    """The device hosting a service, if the graph says so.

    A service can run on a RuntimePlatform (GKE, PCF, on-prem) and
    still be hosted on a device (its endpoint's host). Only a device
    counts here: the bridge needs a network element to path from.
    """
    by_id = {n.id: n for n in topo.nodes}

    def _is_device(node_id: str) -> bool:
        node = by_id.get(node_id)
        return node is not None and _is_network(node)

    for rel in topo.rels:
        if rel.type == "RUNS_ON" and rel.start_id == service_id \
                and _is_device(rel.end_id):
            return rel.end_id
    for rel in topo.rels:
        if rel.type == "EXPOSES_ENDPOINT" and rel.start_id == service_id:
            endpoint = rel.end_id
            for host_rel in topo.rels:
                if (host_rel.type == "ENDPOINT_HOSTED_ON"
                        and host_rel.start_id == endpoint
                        and _is_device(host_rel.end_id)):
                    return host_rel.end_id
    return None


def _shortest_path(topo: Topology, start: str, goal: str) -> list[str] | None:
    """BFS between two devices through network-layer nodes only."""
    by_id = {n.id: n for n in topo.nodes}
    if start not in by_id or goal not in by_id:
        return None
    adjacency: dict[str, set[str]] = {}
    for rel in topo.rels:
        if rel.start_id in by_id and rel.end_id in by_id:
            adjacency.setdefault(rel.start_id, set()).add(rel.end_id)
            adjacency.setdefault(rel.end_id, set()).add(rel.start_id)
    queue: deque[list[str]] = deque([[start]])
    seen = {start}
    while queue:
        path = queue.popleft()
        node_id = path[-1]
        if node_id == goal:
            return path
        for nxt in sorted(adjacency.get(node_id, set())):
            if nxt in seen:
                continue
            if nxt != goal and not _is_network(by_id[nxt]):
                continue
            seen.add(nxt)
            queue.append(path + [nxt])
    return None


def _slug(node_id: str) -> str:
    return node_id.replace(":", "-")


def build_bridge(topo: Topology) -> Topology:
    """Materialize ServiceDependency + NetworkPath for joinable deps."""
    by_id = {n.id: n for n in topo.nodes}
    covered = set()
    for rel in topo.rels:
        if rel.type != "FROM_SERVICE":
            continue
        dep = by_id.get(rel.start_id)
        if dep is None or dep.label != "ServiceDependency":
            continue
        to_rel = next((r for r in topo.rels
                       if r.type == "TO_SERVICE"
                       and r.start_id == rel.start_id), None)
        if to_rel is not None:
            covered.add((rel.end_id, to_rel.end_id))
    for rel in list(topo.rels):
        if rel.type != "DEPENDS_ON":
            continue
        from_id, to_id = rel.start_id, rel.end_id
        if from_id == to_id or (from_id, to_id) in covered:
            continue
        from_node, to_node = by_id.get(from_id), by_id.get(to_id)
        if from_node is None or to_node is None:
            continue
        if not (_is_service(from_node) and _is_service(to_node)):
            continue
        from_host = _host_device(topo, from_id)
        to_host = _host_device(topo, to_id)
        if from_host is None or to_host is None:
            continue
        path = _shortest_path(topo, from_host, to_host)
        if not path:
            continue
        dep_id = f"dep:{_slug(from_id)}-{_slug(to_id)}"
        path_id = f"path:{_slug(from_id)}-{_slug(to_id)}"
        topo.add_node("ServiceDependency", dep_id,
                      discoverySource="bridge", confidence=0.9)
        topo.add_node("NetworkPath", path_id,
                      discoverySource="bridge", confidence=0.9)
        topo.add_rel("FROM_SERVICE", dep_id, from_id)
        topo.add_rel("TO_SERVICE", dep_id, to_id)
        topo.add_rel("HAS_NETWORK_PATH", dep_id, path_id)
        topo.add_rel("CARRIES_TRAFFIC_FOR", path_id, dep_id)
        for element in path:
            topo.add_rel("CONSISTS_OF", path_id, element)
        covered.add((from_id, to_id))
    return topo
