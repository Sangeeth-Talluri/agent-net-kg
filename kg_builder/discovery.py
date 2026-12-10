"""Discovery orchestration: run every enabled connector and merge what
they found into one Topology.

Connectors are named in ``KG_CONNECTORS`` (comma-separated, default
``demo``). Each connector returns a Topology; merging deduplicates nodes
by (label, id) and relationships by (type, start, end), so the same
device seen by Meraki *and* by LLDP appears once.
"""

from __future__ import annotations

from .bridge import build_bridge
from .config import Config
from .connectors import REGISTRY
from .model import Topology


def run_discovery(config: Config) -> Topology:
    topology = Topology()
    for name in config.connectors:
        if name not in REGISTRY:
            raise ValueError(
                f"unknown connector {name!r}; available: {sorted(REGISTRY)}"
            )
        connector = REGISTRY[name]()
        discovered = connector.discover(config)
        topology.merge(discovered)
    return build_bridge(topology)
