"""Graph backends. One interface, two stores — both speak Cypher, so the
loader, queries, and agent run unchanged on either.

- FalkorDB (default): one lightweight container, ``docker compose up -d``.
- Neo4j: ``docker compose --profile neo4j up -d``, ``KG_BACKEND=neo4j``.

Both adapters convert results to ``list[dict]``. Callers pass the
expected column names because the two drivers expose headers differently;
positional mapping keeps the adapter honest on both.
"""

from __future__ import annotations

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
    raise ValueError(f"unknown KG_BACKEND {config.backend!r} (use falkor or neo4j)")
