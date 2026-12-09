"""File connector: load a topology from a JSON file.

Needs ``KG_TOPOLOGY_FILE`` (path to a JSON file). The file is the
graph, in the loader's own terms:

    {
      "nodes": [
        {"id": "device:sw-01", "label": "Switch",
         "labels": ["NetworkDevice"],
         "props": {"hostname": "sw-01", "status": "up"}},
        {"id": "link:uplink-01", "label": "Link",
         "props": {"status": "degraded"}}
      ],
      "rels": [
        {"type": "DEPENDS_ON", "start": "device:sw-01",
         "end": "link:uplink-01"}
      ]
    }

Use it for a topology that lives in a file instead of an API: a
one-off import, a CI fixture, or a canary topology planted by a
benchmark harness (see llm-on-a-stick/). No credentials, no network.
"""

from __future__ import annotations

import json

from ..config import Config
from ..model import Topology
from .base import Connector, ConnectorError, require_env


class FileConnector(Connector):
    name = "file"

    def discover(self, config: Config) -> Topology:
        path = require_env(config.topology_file, "KG_TOPOLOGY_FILE", "file")
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError as exc:
            raise ConnectorError(f"topology file not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConnectorError(f"topology file is not valid JSON: {path} "
                                 f"({exc})") from exc
        if not isinstance(data, dict):
            raise ConnectorError(
                f"topology file must be a JSON object: {path}")
        t = Topology()
        for i, node in enumerate(data.get("nodes", [])):
            if not isinstance(node, dict) or not node.get("id") \
                    or not node.get("label"):
                raise ConnectorError(
                    f"topology file {path}: node {i} needs id and label")
            t.add_node(node["label"], node["id"],
                       labels=node.get("labels", []),
                       **(node.get("props") or {}))
        for i, rel in enumerate(data.get("rels", [])):
            if not isinstance(rel, dict) or not rel.get("type") \
                    or not rel.get("start") or not rel.get("end"):
                raise ConnectorError(
                    f"topology file {path}: rel {i} needs type, start, end")
            t.add_rel(rel["type"], rel["start"], rel["end"],
                      **(rel.get("props") or {}))
        return t
