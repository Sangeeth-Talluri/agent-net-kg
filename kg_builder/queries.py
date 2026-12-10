"""Troubleshooting queries as Cypher.

These are the Cypher versions of the SPARQL queries in
``troubleshooting-queries.md``. They run unchanged on FalkorDB and Neo4j
— both speak Cypher, and the store adapter normalizes the results.

Relationship types use the ontology's property names in SCREAMING_SNAKE:
``dependsOn`` -> ``DEPENDS_ON``, ``hasNetworkPath`` -> ``HAS_NETWORK_PATH``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .store import GraphStore


def blast_radius(store: GraphStore, node_id: str) -> dict:
    """What depends (transitively) on this node? Returns the full chain
    and, separately, the business services in it."""
    things = store.run(
        "MATCH (n)-[:DEPENDS_ON*1..]->(d {id: $id}) "
        "RETURN n.id AS thing, labels(n) AS labels",
        {"id": node_id},
        columns=["thing", "labels"],
    )
    services = store.run(
        "MATCH (s:BusinessService)-[:DEPENDS_ON*1..]->(d {id: $id}) "
        "RETURN s.id AS service",
        {"id": node_id},
        columns=["service"],
    )
    return {
        "node": node_id,
        "things": [t["thing"] for t in things],
        "services": [s["service"] for s in services],
    }


def service_path(store: GraphStore, from_id: str, to_id: str) -> list[str]:
    """The dependency path from one service to another."""
    rows = store.run(
        "MATCH p = (a {id: $from_id})-[:DEPENDS_ON*1..]->(b {id: $to_id}) "
        "RETURN [n IN nodes(p) | n.id] AS path LIMIT 1",
        {"from_id": from_id, "to_id": to_id},
        columns=["path"],
    )
    return rows[0]["path"] if rows else []


def bridge_path(store: GraphStore, dependency_id: str) -> list[dict]:
    """THE bridge query: which network path carries this service
    dependency, and what is on it (with each hop's status)?"""
    return store.run(
        "MATCH (dep:ServiceDependency {id: $id})-[:HAS_NETWORK_PATH]->"
        "(p:NetworkPath)-[:CONSISTS_OF]->(el) "
        "RETURN el.id AS element, labels(el) AS labels, el.status AS status",
        {"id": dependency_id},
        columns=["element", "labels", "status"],
    )


def single_points_of_failure(store: GraphStore) -> list[dict]:
    """Sites with exactly one WAN circuit — the outage list."""
    return store.run(
        "MATCH (s:Site)-[:USES_CIRCUIT]->(c) "
        "WITH s, count(c) AS circuits WHERE circuits = 1 "
        "RETURN s.id AS site, circuits",
        columns=["site", "circuits"],
    )


def what_changed(store: GraphStore, incident_id: str) -> list[dict]:
    """Changes linked to an incident (``causedBy``)."""
    return store.run(
        "MATCH (i:Incident {id: $id})-[:CAUSED_BY]->(c:ChangeEvent) "
        "RETURN c.id AS change, c.lastSeen AS lastSeen",
        {"id": incident_id},
        columns=["change", "lastSeen"],
    )


def firewall_rules(store: GraphStore, subnet_id: str) -> list[dict]:
    """Firewall rules in force on the firewall protecting this subnet."""
    return store.run(
        "MATCH (s:Subnet {id: $id})-[:PROTECTED_BY]->(fw) "
        "MATCH (p:FirewallPolicy)-[:APPLIES_TO]->(fw) "
        "MATCH (r:FirewallRule)-[:ENFORCED_BY]->(p) "
        "RETURN fw.id AS firewall, r.id AS rule, r.action AS action",
        {"id": subnet_id},
        columns=["firewall", "rule", "action"],
    )


def bgp_flaps(store: GraphStore) -> list[dict]:
    """Flapping BGP peers and the prefixes they carry."""
    return store.run(
        "MATCH (p:BGPPeer) WHERE p.status = 'flapping' "
        "MATCH (r:Router)-[:HAS_BGP_SESSION]->(p) "
        "MATCH (r)-[:ADVERTISES]->(prefix:IPPrefix) "
        "RETURN p.id AS peer, r.id AS router, prefix.id AS prefix",
        columns=["peer", "router", "prefix"],
    )


def carrier_blast_radius(store: GraphStore, carrier_id: str) -> list[dict]:
    """Sites on this carrier whose circuit is down."""
    return store.run(
        "MATCH (c:Carrier {id: $id})-[:PROVIDES_CONNECTIVITY_TO]->(s) "
        "MATCH (s)-[:USES_CIRCUIT]->(l:Link) WHERE l.status = 'down' "
        "RETURN s.id AS site",
        {"id": carrier_id},
        columns=["site"],
    )


def mtu_mismatch(store: GraphStore, service_id: str) -> list[dict]:
    """MTU values on interfaces along a service's dependency chain.
    Differing values on one path = silent drops."""
    return store.run(
        "MATCH (a {id: $service_id})-[:DEPENDS_ON*1..]->(d) "
        "MATCH (d)-[:HAS_INTERFACE]->(i) "
        "RETURN i.id AS interface, i.mtu AS mtu",
        {"service_id": service_id},
        columns=["interface", "mtu"],
    )


def get_node(store: GraphStore, node_id: str) -> dict | None:
    """One node by id, with status and labels. None if absent."""
    rows = store.run(
        "MATCH (n {id: $id}) "
        "RETURN n.id AS id, n.status AS status, labels(n) AS labels",
        {"id": node_id},
        columns=["id", "status", "labels"],
    )
    return rows[0] if rows else None


def dependencies_using(store: GraphStore, node_ids: list[str]) -> list[dict]:
    """Service dependencies whose network path runs through any of the
    given nodes — the dependencies a change to those nodes would hit.
    One row per (dependency, changed node)."""
    return store.run(
        "MATCH (d:ServiceDependency)-[:HAS_NETWORK_PATH]->"
        "(p:NetworkPath)-[:CONSISTS_OF]->(n) "
        "WHERE n.id IN $ids "
        "MATCH (d)-[:FROM_SERVICE]->(fs) "
        "MATCH (d)-[:TO_SERVICE]->(ts) "
        "RETURN d.id AS dependency, fs.id AS fromService, "
        "ts.id AS toService, n.id AS changedNode",
        {"ids": node_ids},
        columns=["dependency", "fromService", "toService", "changedNode"],
    )


def healthy_interconnects(store: GraphStore) -> list[dict]:
    """Cloud interconnects that are up — the failover candidates."""
    return store.run(
        "MATCH (l:CloudInterconnect) WHERE l.status = 'up' "
        "RETURN l.id AS link",
        columns=["link"],
    )


def stale_nodes(store: GraphStore, days: int = 7, now: datetime | None = None) -> list[dict]:
    """Nodes whose ``lastSeen`` is older than ``days`` — decommissioned
    devices, dead discovery feeds, or links that no longer exist.
    Filtered in Python: the two backends handle dates differently.
    ``now`` is injectable so benchmarks and tests can pin the clock."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    rows = store.run(
        "MATCH (n) WHERE n.lastSeen IS NOT NULL "
        "RETURN n.id AS id, n.lastSeen AS lastSeen",
        columns=["id", "lastSeen"],
    )
    stale = []
    for row in rows:
        try:
            seen = datetime.fromisoformat(str(row["lastSeen"]).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue
        if seen < cutoff:
            stale.append(row)
    return stale


def agent_session(store: GraphStore, session_id: str) -> list[dict]:
    """What did an agent session conclude, and on what evidence?"""
    return store.run(
        "MATCH (s:TroubleshootingSession {id: $id})-[:HAS_HYPOTHESIS]->(h) "
        "OPTIONAL MATCH (h)-[:SUPPORTED_BY]->(e) "
        "OPTIONAL MATCH (h)-[:IDENTIFIES_ROOT_CAUSE]->(rc) "
        "RETURN h.id AS hypothesis, collect(e.id) AS evidence, "
        "rc.id AS rootCause",
        {"id": session_id},
        columns=["hypothesis", "evidence", "rootCause"],
    )
