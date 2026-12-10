"""Change impact: what breaks if we change this?

Troubleshooting asks "what is broken?". Change impact asks the
question a team asks *before* they touch the network: "if we take this
link, device, or circuit down — for maintenance, a migration, a
decommission — what breaks, and is there another way?"

It is the same graph, read the other way round. The blast radius of
the changed nodes gives the affected services; the service
dependencies whose network path runs through a changed node are the
dependencies the change would hit; and a healthy cloud interconnect
that does not depend on any changed node is a failover candidate —
the way around, if one exists.

Verdicts:
- ``no service impact``: nothing in the graph depends on the nodes.
- ``mitigated``: services are affected, but every affected dependency
  has a failover candidate.
- ``blocking``: a service is affected and some affected dependency has
  no failover candidate — the change breaks it with no way around in
  the graph.
- ``service impact, no modeled path``: services are affected, but no
  service dependency's path runs through the changed nodes, so the
  bridge has no path to check. The impact is real; the route is not
  modeled (a service with no device host, for example).
"""

from __future__ import annotations

from . import queries as q
from .store import GraphStore


def _group_deps(rows: list[dict]) -> list[dict]:
    """One entry per dependency, with every changed node on its path."""
    grouped: dict[str, dict] = {}
    for row in rows:
        dep = grouped.setdefault(row["dependency"], {
            "dependency": row["dependency"],
            "fromService": row["fromService"],
            "toService": row["toService"],
            "changedNodes": set(),
        })
        dep["changedNodes"].add(row["changedNode"])
    return [grouped[k] for k in sorted(grouped)]


def change_impact(store: GraphStore, node_ids: list[str]) -> dict:
    """Impact of changing (taking down, reconfiguring, replacing) the
    given nodes."""
    node_ids = [n for n in node_ids if n]
    affected_things: set[str] = set()
    affected_services: set[str] = set()
    for node_id in node_ids:
        radius = q.blast_radius(store, node_id)
        affected_things.update(radius["things"])
        affected_services.update(radius["services"])
    # A failover candidate must not depend on anything being changed.
    changed_things = set(node_ids) | affected_things
    candidates = [row["link"] for row in q.healthy_interconnects(store)
                  if row["link"] not in changed_things]
    affected = []
    for dep in _group_deps(q.dependencies_using(store, node_ids)):
        affected.append({
            "dependency": dep["dependency"],
            "from_service": dep["fromService"],
            "to_service": dep["toService"],
            "changed_on_path": sorted(dep["changedNodes"]),
            "failover_candidates": candidates,
        })
    if not affected_services:
        verdict = "no service impact"
    elif not affected:
        verdict = "service impact, no modeled path"
    elif all(a["failover_candidates"] for a in affected):
        verdict = "mitigated"
    else:
        verdict = "blocking"
    return {
        "changed": sorted(node_ids),
        "affected_services": sorted(affected_services),
        "affected_things": sorted(affected_things),
        "affected_dependencies": affected,
        "verdict": verdict,
    }
