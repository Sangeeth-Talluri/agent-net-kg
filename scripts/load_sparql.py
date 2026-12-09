#!/usr/bin/env python3
"""Load the graph into a local Fuseki SPARQL endpoint.

    docker compose --profile sparql up -d fuseki
    python scripts/load_sparql.py                 # demo data
    KG_CONNECTORS=netbox python scripts/load_sparql.py

Creates the dataset if it does not exist, then replaces its default
graph with the exported topology. Browse the playground at
http://localhost:3030 (dataset: agent-net-kg) or use the YASGUI page
at docs/site/sparql.html.
"""

from __future__ import annotations

import requests

from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.export import export_turtle

FUSEKI = "http://localhost:3030"
DATASET = "agent-net-kg"


def main() -> None:
    config = Config.from_env()
    ttl = export_turtle(run_discovery(config))
    resp = requests.post(
        f"{FUSEKI}/$/datasets", data={"dbName": DATASET, "dbType": "tdb2"}
    )
    if resp.status_code not in (200, 201, 409):  # 409: dataset exists
        resp.raise_for_status()
    resp = requests.put(
        f"{FUSEKI}/{DATASET}/data",
        data=ttl.encode(),
        headers={"Content-Type": "text/turtle"},
    )
    resp.raise_for_status()
    print(
        f"loaded {len(ttl)} bytes of Turtle into {FUSEKI}/{DATASET} "
        f"from: {', '.join(config.connectors)}"
    )


if __name__ == "__main__":
    main()
