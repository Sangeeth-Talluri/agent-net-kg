#!/usr/bin/env python3
"""Generate docs/site/sparql.html — a YASGUI playground page with the
12 queries from sparql/queries/ preloaded.

The .rq files are the source of truth (extracted from
troubleshooting-queries.md by scripts/extract_sparql.py); this script
inlines them into the page so it works from GitHub Pages with no
fetching. CI checks the page is in sync.

Run: python scripts/gen_sparql_page.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERIES_DIR = ROOT / "sparql" / "queries"
OUT = ROOT / "docs" / "site" / "sparql.html"

TITLES = {
    "01-blast-radius": "Blast radius — what breaks if this link dies?",
    "02-path-trace": "Path trace — how does checkout reach payment?",
    "02b-bridge": "The bridge — which network path carries checkout → payment?",
    "03-spof-sites": "Single points of failure — sites with one WAN circuit",
    "03b-spof-devices": "Single points of failure — devices with one upstream",
    "04-what-changed": "What changed? — changes on the incident's path",
    "05-firewall-block": "Firewall block check — is a rule blocking checkout?",
    "06-bgp-flap": "BGP flap — which peers are flapping?",
    "07-carrier-blast-radius": "Carrier blast radius — every branch on ISP-A",
    "08-mtu-mismatch": "MTU mismatch — silent drops along the path",
    "09-stale-topology": "Stale topology — what haven't we seen lately?",
    "10-agent-session": "Agent session — what did the agent conclude?",
}


def main() -> None:
    queries = {}
    for path in sorted(QUERIES_DIR.glob("*.rq")):
        queries[path.stem] = path.read_text()
    assert set(queries) == set(TITLES), (
        f"query files and TITLES disagree: "
        f"{set(queries) ^ set(TITLES)}"
    )
    options = "\n".join(
        f'      <option value="{stem}">{title}</option>'
        for stem, title in TITLES.items()
    )
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>agent-net-kg — SPARQL playground</title>
<link href="https://unpkg.com/@triply/yasgui@4/build/yasgui.min.css" rel="stylesheet">
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:1100px;margin:0 auto;
padding:2rem 1rem;color:#1f2328}}
select{{padding:.5rem;font-size:1rem;margin:.5rem 0}}
a{{color:#0969da}}
</style></head><body>
<h1>SPARQL playground</h1>
<p>Run the project's queries against a local Fuseki endpoint. First start it
and load the demo graph:</p>
<pre><code>docker compose --profile sparql up -d fuseki
python scripts/load_sparql.py</code></pre>
<p>Endpoint: <code>http://localhost:3030/agent-net-kg/sparql</code> ·
<a href="https://github.com/Sangeeth-Talluri/agent-net-kg/blob/main/sparql/README.md">playground docs</a> ·
<a href="index.html">ontology docs</a></p>
<label>Query:
<select id="query-picker" onchange="loadQuery(this.value)">
{options}
</select></label>
<div id="yasgui"></div>
<script src="https://unpkg.com/@triply/yasgui@4/build/yasgui.min.js"></script>
<script>
const QUERIES = {json.dumps(queries, indent=2)};
const yasgui = new Yasgui(document.getElementById("yasgui"), {{
  requestConfig: {{ endpoint: "http://localhost:3030/agent-net-kg/sparql" }},
}});
function loadQuery(name) {{
  yasgui.getTab().yasqe.setValue(QUERIES[name]);
}}
loadQuery("02b-bridge");
</script>
</body></html>
"""
    OUT.write_text(page)
    print(f"wrote {OUT} ({len(queries)} queries)")


if __name__ == "__main__":
    main()
