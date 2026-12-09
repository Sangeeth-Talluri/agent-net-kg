# Contributing

Thanks for helping make this ontology better. Network engineers, SREs,
architects, and graph people are all welcome.

## Ways to contribute

- **New classes / properties** — a device type, link type, or relationship
  the ontology doesn't cover yet (e.g. 5G backup, SASE, OT/IoT networks)
- **New connectors** — a system the graph should pull from (controller,
  cloud, CMDB, monitoring, ITSM)
- **Discovery mappings** — how to populate the graph from a system you use
  (controller, CMDB, cloud, monitoring)
- **Troubleshooting queries** — a SPARQL/Cypher query that solved a real
  incident, with the story of the incident
- **Sample data** — realistic topologies (fictionalized, no real IPs or
  hostnames) that exercise the ontology
- **Docs, fixes, typos** — always welcome

## How to contribute

1. Fork the repo and create a branch: `git checkout -b add-5g-backup-link`
2. Keep changes small and focused — one concept per PR
3. If you add a class or property, add it to `ontology.ttl` **and** document
   it in `docs/guide.md`
4. If you add a query, add it to `troubleshooting-queries.md` with a
   one-line comment explaining when to use it — and to `kg_builder/queries.py`
   as Cypher, with a test in `tests/test_queries.py`
5. Validate: `python -m pytest tests/ -q` and
   `python3 -c "import rdflib; rdflib.Graph().parse('ontology.ttl', format='turtle')"`
   (CI runs both automatically on every PR)
6. Open a PR with a clear description of **what changed and why**

## Ground rules

- **No real data.** Never commit real hostnames, IPs, circuit IDs, API keys,
  or customer names. All examples must be fictionalized.
- **Backwards compatible first.** Renaming a class or property breaks
  everyone's queries — propose renames as an issue before a PR.
- **Plain language.** The ontology is for network engineers, not just
  semantic-web specialists. Every class and property needs a one-line
  `rdfs:comment` a tired on-call engineer can understand.

## Good first issues

Look for the `good first issue` label — usually a missing device type, a
query for a common incident, or a docs improvement.
