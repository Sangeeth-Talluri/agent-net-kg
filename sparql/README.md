# SPARQL playground

Run the project's queries against a real SPARQL endpoint instead of
reading them in a document. The queries are the 12 `.rq` files in
`sparql/queries/`, extracted from `troubleshooting-queries.md` by
`scripts/extract_sparql.py` — edit the `.md`, re-run the script.

## Start Fuseki and load the graph

```bash
docker compose --profile sparql up -d fuseki
python scripts/load_sparql.py                 # demo data
KG_CONNECTORS=netbox python scripts/load_sparql.py
```

Fuseki runs at http://localhost:3030 (admin password `agent-net-kg`).
The dataset is `agent-net-kg`.

## Run a query

- **Browser UI:** open http://localhost:3030, pick the `agent-net-kg`
  dataset, paste a query from `sparql/queries/`.
- **YASGUI page:** open `docs/site/sparql.html` (also live on the
  [docs site](https://sangeeth-talluri.github.io/agent-net-kg/sparql.html))
  — the 12 queries are preloaded, the endpoint is prefilled.
- **curl:**

```bash
curl -G http://localhost:3030/agent-net-kg/sparql \
  --data-urlencode "query=$(cat sparql/queries/02b-bridge.rq)" \
  -H "Accept: application/sparql-results+json"
```

## What to try first

1. `02b-bridge.rq` — the query the whole project exists for: which
   network path carries checkout → payment, and what is on it?
2. `01-blast-radius.rq` — what breaks if the Direct Connect dies?
3. `03-spof-sites.rq` — returns nothing on the Acme dataset (it has
   no single-WAN site). Load the campus dataset instead; see
   `sample-instances-campus.ttl`.
