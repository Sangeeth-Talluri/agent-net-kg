"""Custom-KG adapter: bring your own service graph.

Needs ``KG_SERVICE_GRAPH`` (a JSON file with the service graph in the
same shape as the ``file`` connector: ``{"nodes": [...], "rels":
[...]}``) and ``KG_SERVICE_MAPPING`` (a YAML file that says what your
graph's labels and relationship types mean). This is the adapter for a
service graph you built yourself — the one this project was built to
bridge from.

Mapping file (YAML)::

    services:
      Service: BusinessService      # source label -> ontology class
      Microservice: APIService
      API: APIService
      Database: Database
    dependencies:
      - DEPENDS_ON
      - CALLS
    endpoints:
      Endpoint: host               # source label -> property naming the host device
    host_rels:
      - RUNS_ON                    # source rel types that mean "runs on a device"

Source ids that already contain a ``:`` are used as-is (``svc:checkout``);
others get the class's conventional prefix (``svc:``, ``app:``,
``db:``). The connector emits service nodes, ``dependsOn``
relationships, and ServiceEndpoint nodes with ``endpointHostedOn``
where the host is known. It does not create ServiceDependency or
NetworkPath nodes — ``kg_builder/bridge.py`` builds those after
discovery, when both services have a resolvable hosting device and a
network path exists between them.
"""

from __future__ import annotations

import json

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env

_PREFIX = {
    "BusinessService": "svc",
    "APIService": "app",
    "WebApplication": "app",
    "BusinessApplication": "app",
    "Database": "db",
    "ServiceEndpoint": "endpoint",
}


class CustomKGConnector(Connector):
    name = "custom-kg"

    def discover(self, config: Config) -> Topology:
        graph_path = require_env(
            config.service_graph_file, "KG_SERVICE_GRAPH", "custom-kg")
        mapping_path = require_env(
            config.service_mapping_file, "KG_SERVICE_MAPPING", "custom-kg")
        try:
            with open(graph_path, encoding="utf-8") as handle:
                graph = json.load(handle)
        except FileNotFoundError as exc:
            raise ConnectorError(
                f"service graph file not found: {graph_path}") from exc
        except json.JSONDecodeError as exc:
            raise ConnectorError(
                f"service graph is not valid JSON: {graph_path} ({exc})"
            ) from exc
        try:
            import yaml
        except ImportError as exc:
            raise ConnectorError(
                "custom-kg mapping needs PyYAML: pip install pyyaml"
            ) from exc
        try:
            with open(mapping_path, encoding="utf-8") as handle:
                mapping = yaml.safe_load(handle) or {}
        except FileNotFoundError as exc:
            raise ConnectorError(
                f"service mapping file not found: {mapping_path}") from exc
        return _build(graph, mapping)


def _node_id(source_id: str, label: str) -> str:
    if ":" in source_id:
        return source_id
    return f"{_PREFIX.get(label, 'app')}:{source_id}"


def _build(graph: dict, mapping: dict) -> Topology:
    services = mapping.get("services") or {}
    dependencies = set(mapping.get("dependencies") or [])
    endpoints = mapping.get("endpoints") or {}
    host_rels = set(mapping.get("host_rels") or ["RUNS_ON"])
    name_prop = mapping.get("name_property", "name")
    t = Topology()
    # First pass: service and endpoint nodes.
    node_ids: dict[str, str] = {}
    for node in graph.get("nodes", []):
        labels = node.get("labels") or []
        props = node.get("props") or {}
        source_id = node.get("id", "")
        matched = [services[l] for l in labels if l in services]
        if matched:
            label = matched[0]
            node_id = _node_id(source_id, label)
            t.add_node(label, node_id,
                       name=props.get(name_prop, source_id),
                       discoverySource="Custom KG", confidence=0.9)
            node_ids[source_id] = node_id
            continue
        matched_endpoint = [l for l in labels if l in endpoints]
        if matched_endpoint:
            node_id = _node_id(source_id, "ServiceEndpoint")
            t.add_node("ServiceEndpoint", node_id,
                       name=props.get(name_prop, source_id),
                       discoverySource="Custom KG", confidence=0.9)
            node_ids[source_id] = node_id
            host_prop = endpoints[matched_endpoint[0]]
            host = props.get(host_prop)
            if host:
                t.add_rel("ENDPOINT_HOSTED_ON", node_id,
                          _node_id(str(host), "Router"))
    # Second pass: relationships.
    for rel in graph.get("rels", []):
        rel_type = rel.get("type", "")
        start, end = rel.get("start", ""), rel.get("end", "")
        if rel_type in dependencies:
            if start in node_ids and end in node_ids:
                t.add_rel("DEPENDS_ON", node_ids[start], node_ids[end])
        elif rel_type in host_rels:
            if start in node_ids:
                t.add_rel("RUNS_ON", node_ids[start],
                          _node_id(end, "Router"))
        elif (rel_type == "EXPOSES_ENDPOINT" and start in node_ids
                and end in node_ids):
            t.add_rel("EXPOSES_ENDPOINT", node_ids[start],
                      node_ids[end])
    return t
