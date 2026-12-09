"""In-memory fake graph store for tests. Matches canned rows by
distinctive substrings of the Cypher, and records every write.
"""

from __future__ import annotations


class FakeStore:
    def __init__(self):
        self.executed: list[tuple[str, dict]] = []
        self.rows: dict[str, list[dict]] = {}

    def run(self, cypher, params=None, columns=None):
        for key, rows in self.rows.items():
            if key in cypher:
                return [dict(row) for row in rows]
        return []

    def execute(self, cypher, params=None):
        self.executed.append((cypher, params or {}))

    def ensure_schema(self):
        pass

    def close(self):
        pass
