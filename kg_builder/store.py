"""Graph backends. One interface, three stores — the two database
backends speak Cypher, and the in-memory store answers the pipeline's
own queries from data held in Python, so the loader, queries, and
agent run unchanged on any of them.

- FalkorDB (default): one lightweight container, ``docker compose up -d``.
- Neo4j: ``docker compose --profile neo4j up -d``, ``KG_BACKEND=neo4j``.
- Memory: no database at all, ``KG_BACKEND=memory``. The zero-dependency
  demo and the test backend — and the honest way to try the agent
  before committing to a database.

Both database adapters convert results to ``list[dict]``. Callers pass
the expected column names because the two drivers expose headers
differently; positional mapping keeps the adapter honest on both.
"""

from __future__ import annotations

import re
from contextlib import suppress
from typing import Protocol

from .config import Config


class GraphStore(Protocol):
    def run(
        self, cypher: str, params: dict | None = None, columns: list[str] | None = None
    ) -> list[dict]:
        """Run a read query, return one dict per row."""
        ...

    def execute(self, cypher: str, params: dict | None = None) -> None:
        """Run a write query, discarding the result."""
        ...

    def ensure_schema(self) -> None:
        """Create indexes/constraints. Best-effort: logs and continues."""
        ...

    def close(self) -> None:
        ...


class MemoryStore:
    """In-memory graph store: the zero-dependency demo backend.

    ``execute`` applies the loader's MERGE statements to dicts; ``run``
    answers the pipeline's own queries (the 10 in ``queries.py`` plus
    the agent's lookups) by traversing those dicts. It is not a Cypher
    engine — an arbitrary query raises a clear error telling the user
    to use FalkorDB or Neo4j. What it is for: trying the agent with no
    infrastructure, and tests that need a real graph, not canned rows.
    """

    _NODE_MERGE = re.compile(r"MERGE \(n:([A-Za-z0-9_:]+) \{id: \$id\}\)")
    _REL_MERGE = re.compile(r"\[r:([A-Z_]+)\]")

    def __init__(self, config: Config | None = None):
        self.nodes: dict[str, dict] = {}
        self.rels: list[dict] = []

    # -- writes -------------------------------------------------------
    def execute(self, cypher, params=None):
        params = params or {}
        m = self._NODE_MERGE.search(cypher)
        if m and "id" in params:
            node_id = params["id"]
            existing = self.nodes.get(node_id, {"labels": [], "props": {}})
            labels = m.group(1).split(":")
            existing["labels"] = list(dict.fromkeys(existing["labels"] + labels))
            existing["props"] = {**existing["props"], **params.get("props", {}),
                                 "id": node_id}
            self.nodes[node_id] = existing
            return
        m = self._REL_MERGE.search(cypher)
        if m and "start_id" in params:
            rel = {"start": params["start_id"], "type": m.group(1),
                   "end": params["end_id"], "props": params.get("props", {})}
            if not any(r["start"] == rel["start"] and r["type"] == rel["type"]
                       and r["end"] == rel["end"] for r in self.rels):
                self.rels.append(rel)
            return
        # CREATE INDEX and anything else: no-op in memory.

    def ensure_schema(self) -> None:
        pass

    def close(self) -> None:
        pass

    # -- reads --------------------------------------------------------
    def _out(self, node_id: str, rel_type: str) -> list[str]:
        return [r["end"] for r in self.rels
                if r["start"] == node_id and r["type"] == rel_type]

    def _in(self, node_id: str, rel_type: str) -> list[str]:
        return [r["start"] for r in self.rels
                if r["end"] == node_id and r["type"] == rel_type]

    def _reachable(self, start: str, rel_type: str) -> list[str]:
        """Transitive closure over one relationship type, BFS order."""
        seen, frontier = [], [start]
        visited = {start}
        while frontier:
            nxt = []
            for node_id in frontier:
                for target in self._out(node_id, rel_type):
                    if target not in visited:
                        visited.add(target)
                        seen.append(target)
                        nxt.append(target)
            frontier = nxt
        return seen

    def _reverse_reachable(self, target: str, rel_type: str) -> list[str]:
        seen, frontier = [], [target]
        visited = {target}
        while frontier:
            nxt = []
            for node_id in frontier:
                for source in self._in(node_id, rel_type):
                    if source not in visited:
                        visited.add(source)
                        seen.append(source)
                        nxt.append(source)
            frontier = nxt
        return seen

    def _bfs_path(self, start: str, goal: str, rel_type: str) -> list[str]:
        if start == goal:
            return [start]
        prev, frontier = {}, [start]
        visited = {start}
        while frontier:
            nxt = []
            for node_id in frontier:
                for target in self._out(node_id, rel_type):
                    if target in visited:
                        continue
                    visited.add(target)
                    prev[target] = node_id
                    if target == goal:
                        path = [goal]
                        while path[-1] != start:
                            path.append(prev[path[-1]])
                        return list(reversed(path))
                    nxt.append(target)
            frontier = nxt
        return []

    def run(self, cypher, params=None, columns=None):
        p = params or {}
        c = " ".join(cypher.split())
        if c.startswith("RETURN 1"):  # doctor check
            return [{"n": 1}]
        if "MATCH (n {id: $id})" in c:  # get_node
            node = self.nodes.get(p["id"])
            if node is None:
                return []
            return [{"id": p["id"], "status": node["props"].get("status"),
                     "labels": node["labels"]}]
        if "CONTAINS $q" in c:  # _find_service
            q = p["q"].lower()
            for node_id, node in self.nodes.items():
                if "BusinessService" not in node["labels"]:
                    continue
                name = str(node["props"].get("name", ""))
                if q in node_id.lower() or q in name.lower():
                    return [{"service": node_id, "name": name}]
            return []
        if "MATCH p = (a {id: $from_id})" in c:  # service_path
            path = self._bfs_path(p["from_id"], p["to_id"], "DEPENDS_ON")
            return [{"path": path}] if path else []
        if "AS dependency" in c:  # dependencies_using (before the
            # _dependency_chain branch: "d.id AS dependency" contains
            # "d.id AS dep" as a substring)
            out = []
            for d in self.rels:
                if d["type"] != "HAS_NETWORK_PATH":
                    continue
                dep, path_id = d["start"], d["end"]
                fs = next((x["end"] for x in self.rels
                           if x["type"] == "FROM_SERVICE"
                           and x["start"] == dep), None)
                ts = next((x["end"] for x in self.rels
                           if x["type"] == "TO_SERVICE"
                           and x["start"] == dep), None)
                for el in self._out(path_id, "CONSISTS_OF"):
                    if el in p["ids"]:
                        out.append({"dependency": dep, "fromService": fs,
                                    "toService": ts, "changedNode": el})
            return out
        if "RETURN d.id AS dep" in c:  # _dependency_chain
            return [
                {"dep": d, "status": self.nodes[d]["props"].get("status"),
                 "labels": self.nodes[d]["labels"]}
                for d in self._reachable(p["id"], "DEPENDS_ON")
            ]
        if "RETURN n.id AS thing" in c:  # blast_radius things
            return [
                {"thing": n, "labels": self.nodes[n]["labels"]}
                for n in self._reverse_reachable(p["id"], "DEPENDS_ON")
            ]
        if "RETURN s.id AS service" in c:  # blast_radius services
            return [
                {"service": n}
                for n in self._reverse_reachable(p["id"], "DEPENDS_ON")
                if "BusinessService" in self.nodes[n]["labels"]
            ]
        if "FROM_SERVICE" in c:  # agent: dependencies of a service
            return [{"dep": r["start"]} for r in self.rels
                    if r["type"] == "FROM_SERVICE" and r["end"] == p["id"]]
        if "HAS_NETWORK_PATH" in c:  # bridge_path
            out = []
            for path_id in self._out(p["id"], "HAS_NETWORK_PATH"):
                for el in self._out(path_id, "CONSISTS_OF"):
                    node = self.nodes[el]
                    out.append({"element": el, "labels": node["labels"],
                                "status": node["props"].get("status")})
            return out
        if "IMPACTED_BY" in c:  # agent: incidents hitting a service
            return [{"incident": r["end"]} for r in self.rels
                    if r["type"] == "IMPACTED_BY" and r["start"] == p["id"]]
        if "CAUSED_BY" in c:  # what_changed
            return [
                {"change": r["end"],
                 "lastSeen": self.nodes[r["end"]]["props"].get("lastSeen")}
                for r in self.rels
                if r["type"] == "CAUSED_BY" and r["start"] == p["id"]
            ]
        if "BGPPeer" in c:  # bgp_flaps
            out = []
            for peer_id, peer in self.nodes.items():
                if ("BGPPeer" not in peer["labels"]
                        or peer["props"].get("status") != "flapping"):
                    continue
                for r in self.rels:
                    if r["type"] == "HAS_BGP_SESSION" and r["end"] == peer_id:
                        router = r["start"]
                        for a in self.rels:
                            if (a["type"] == "ADVERTISES" and a["start"] == router
                                    and "IPPrefix" in self.nodes[a["end"]]["labels"]):
                                out.append({"peer": peer_id, "router": router,
                                            "prefix": a["end"]})
            return out
        if "CloudInterconnect) WHERE" in c:  # healthy interconnects
            return [{"link": n} for n, node in self.nodes.items()
                    if "CloudInterconnect" in node["labels"]
                    and node["props"].get("status") == "up"]
        if "count(c)" in c:  # single_points_of_failure
            counts: dict[str, int] = {}
            for r in self.rels:
                if r["type"] == "USES_CIRCUIT":
                    counts[r["start"]] = counts.get(r["start"], 0) + 1
            return [{"site": s, "circuits": 1}
                    for s, n in counts.items() if n == 1]
        if "PROTECTED_BY" in c:  # firewall_rules
            out = []
            for fw in self._out(p["id"], "PROTECTED_BY"):
                for pol in self._in(fw, "APPLIES_TO"):
                    for rule in self._in(pol, "ENFORCED_BY"):
                        out.append({"firewall": fw, "rule": rule,
                                    "action": self.nodes[rule]["props"].get("action")})
            return out
        if "PROVIDES_CONNECTIVITY_TO" in c:  # carrier_blast_radius
            out = []
            for site in self._out(p["id"], "PROVIDES_CONNECTIVITY_TO"):
                for r in self.rels:
                    if (r["type"] == "USES_CIRCUIT" and r["start"] == site
                            and self.nodes[r["end"]]["props"].get("status") == "down"):
                        out.append({"site": site})
                        break
            return out
        if "HAS_INTERFACE" in c:  # mtu_mismatch
            out = []
            for d in self._reachable(p["service_id"], "DEPENDS_ON"):
                for iface in self._out(d, "HAS_INTERFACE"):
                    out.append({"interface": iface,
                                "mtu": self.nodes[iface]["props"].get("mtu")})
            return out
        if "n.lastSeen IS NOT NULL" in c:  # stale_nodes
            return [{"id": n, "lastSeen": node["props"]["lastSeen"]}
                    for n, node in self.nodes.items()
                    if node["props"].get("lastSeen") is not None]
        if "HAS_HYPOTHESIS" in c:  # agent_session
            out = []
            for r in self.rels:
                if r["type"] == "HAS_HYPOTHESIS" and r["start"] == p["id"]:
                    h = r["end"]
                    out.append({
                        "hypothesis": h,
                        "evidence": self._out(h, "SUPPORTED_BY"),
                        "rootCause": next(
                            (e["end"] for e in self.rels
                             if e["type"] == "IDENTIFIES_ROOT_CAUSE"
                             and e["start"] == h),
                            None,
                        ),
                    })
            return out
        raise RuntimeError(
            "memory backend cannot run this Cypher; "
            "use FalkorDB or Neo4j for arbitrary queries"
        )


class FalkorDBStore:
    def __init__(self, config: Config):
        try:
            from falkordb import FalkorDB
        except ImportError as exc:  # pragma: no cover - missing optional dep
            raise RuntimeError(
                "FalkorDB backend needs the falkor extra: pip install -e '.[falkor]'"
            ) from exc
        self._db = FalkorDB(host=config.falkor_host, port=config.falkor_port)
        self._graph = self._db.select_graph(config.falkor_graph)

    def run(self, cypher, params=None, columns=None):
        result = self._graph.query(cypher, params or {})
        rows = result.result_set or []
        if columns is None:
            return [dict(enumerate(row)) for row in rows]
        return [dict(zip(columns, row)) for row in rows]

    def execute(self, cypher, params=None):
        self._graph.query(cypher, params or {})

    def ensure_schema(self) -> None:
        for label, prop in [
            ("Device", "id"),
            ("Site", "id"),
            ("Link", "id"),
            ("BusinessService", "id"),
            ("ServiceDependency", "id"),
            ("NetworkPath", "id"),
        ]:
            with suppress(Exception):  # index already exists, or backend predates it
                self.execute(f"CREATE INDEX ON :{label}({prop})")

    def close(self) -> None:
        pass


class Neo4jStore:
    def __init__(self, config: Config):
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:  # pragma: no cover - missing optional dep
            raise RuntimeError(
                "Neo4j backend needs the neo4j extra: pip install -e '.[neo4j]'"
            ) from exc
        self._driver = GraphDatabase.driver(
            config.neo4j_uri, auth=(config.neo4j_user, config.neo4j_password)
        )

    def run(self, cypher, params=None, columns=None):
        with self._driver.session() as session:
            result = session.run(cypher, **(params or {}))
            return [record.data() for record in result]

    def execute(self, cypher, params=None):
        with self._driver.session() as session:
            session.run(cypher, **(params or {})).consume()

    def ensure_schema(self) -> None:
        for label in [
            "Device",
            "Site",
            "Link",
            "BusinessService",
            "ServiceDependency",
            "NetworkPath",
        ]:
            with suppress(Exception):  # constraint already exists
                self.execute(
                    f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) "
                    f"REQUIRE n.id IS UNIQUE"
                )

    def close(self) -> None:
        self._driver.close()


def get_store(config: Config) -> GraphStore:
    if config.backend == "neo4j":
        return Neo4jStore(config)
    if config.backend == "falkor":
        return FalkorDBStore(config)
    if config.backend == "memory":
        return MemoryStore(config)
    raise ValueError(
        f"unknown KG_BACKEND {config.backend!r} (use falkor, neo4j, or memory)"
    )
