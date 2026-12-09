#!/usr/bin/env python3
"""Extract the SPARQL queries from troubleshooting-queries.md into
sparql/queries/*.rq — the playground's query files.

One source of truth: edit the .md, re-run this script. CI checks the
.rq files are in sync, so the playground can never drift from the
documented queries.

Run: python scripts/extract_sparql.py
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "troubleshooting-queries.md"
OUT = ROOT / "sparql" / "queries"

# In file order. The script asserts the .md has exactly this many
# SPARQL blocks, so adding a query means adding a line here.
QUERIES = [
    "01-blast-radius.rq",
    "02-path-trace.rq",
    "02b-bridge.rq",
    "03-spof-sites.rq",
    "03b-spof-devices.rq",
    "04-what-changed.rq",
    "05-firewall-block.rq",
    "06-bgp-flap.rq",
    "07-carrier-blast-radius.rq",
    "08-mtu-mismatch.rq",
    "09-stale-topology.rq",
    "10-agent-session.rq",
]


def main() -> None:
    blocks = re.findall(r"```sparql\n(.*?)```", SRC.read_text(), re.DOTALL)
    assert len(blocks) == len(QUERIES), (
        f"expected {len(QUERIES)} SPARQL blocks in {SRC.name}, "
        f"found {len(blocks)} — update QUERIES in this script"
    )
    OUT.mkdir(parents=True, exist_ok=True)
    for filename, block in zip(QUERIES, blocks):
        (OUT / filename).write_text(block.strip() + "\n")
    print(f"wrote {len(QUERIES)} queries to {OUT}")


if __name__ == "__main__":
    main()
