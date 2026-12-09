# Changelog

All notable changes to agent-net-kg are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.2.0] - 2026-12-09

### Added

- NetBox connector (`netbox`): read-only import of sites, devices,
  circuits, circuit terminations, and prefixes from the NetBox API, with
  `NETBOX_URL` / `NETBOX_TOKEN` / `NETBOX_SITE`. Every node carries
  `discoverySource "NetBox API"`, `confidence 0.9`, and `lastSeen`, so
  the graph can show drift between intended state (NetBox) and actual
  state (live connectors). Covered by tests with a fake transport,
  including a SHACL-conformance check on the exported topology.
- MCP server (`kg-mcp`): the graph as tools for AI assistants —
  `blast_radius`, `bridge_path`, `bgp_flaps`, `spof`, `what_changed`,
  `troubleshoot` over stdio (MCP Python SDK 2.x). Tested through the
  MCP protocol against the real demo graph in memory.
- SPARQL playground: Fuseki service under the `sparql` Docker Compose
  profile, `scripts/load_sparql.py` to load the graph, the 12 queries
  extracted from `troubleshooting-queries.md` into `sparql/queries/`
  (kept in sync by CI), and a YASGUI page at `docs/site/sparql.html`.
  The playground queries are tested: they parse, and the blast-radius
  and bridge queries return the right answers against the sample graph.
- Second dataset: a small campus (`sample-instances-campus.ttl`,
  connector `campus`) with a ground-truth single point of failure — one
  WAN circuit, one ISP. The SPOF query returns NorthCampus; Acme
  returns none. Closes good first issue #1.
- Scored benchmark (`scripts/run_benchmark.py`, `BENCHMARKS.md`): the
  10 troubleshooting queries against ground truth on both datasets —
  11/11 exact in this release, enforced by CI.
- Demo video (`docs/assets/demo.mp4`, 91 seconds): the terminal demo
  with narration, script in `docs/assets/demo-narration.txt`.
- `net:name` datatype property in the ontology: the demo connector and
  RDF export already used it; the ontology now defines it.

### Fixed

- The SPOF SPARQL query targeted `net:BranchOffice` only; it now
  targets `net:Site`, matching the Cypher query and the campus dataset.
- The NetBox connector initially had the circuit (a `Link`) providing
  connectivity to the site; the ontology says the `Carrier` does. The
  carrier node now carries `providesConnectivityTo`.

## [0.1.0] - 2026-12-09

First public release.

### Added

- Network topology ontology (OWL/RDF, Turtle): 8 layers from business
  services down to physical devices and links, plus an agent bridge layer
  (ServiceDependency, NetworkPath, Hypothesis, Evidence, RootCause,
  TroubleshootingSession) so troubleshooting agents can cross from the
  service graph into the network layer.
- Sample dataset: a fictional generic enterprise ("Acme Corp") with branch
  offices, a distribution center, HQ data center, Equinix Ashburn, AWS and
  Azure, dual ISPs, SD-WAN, firewalls, Direct Connect and ExpressRoute,
  plus a live incident (checkout latency from a degraded Direct Connect
  and a flapping BGP peer).
- Working Python pipeline: normalized topology model, idempotent Cypher
  MERGE loader, and graph backends for FalkorDB (default) and Neo4j.
- Connectors for Cisco Meraki, Cisco DNA Center, AWS, Azure, Equinix
  Fabric, SNMP LLDP, ServiceNow CMDB, and BGP files, plus a built-in demo
  connector that needs no credentials.
- Rule-based troubleshooting agent CLI (`kg-troubleshoot`) with an
  optional Replicate-hosted LLM summary.
- 10 troubleshooting queries as Cypher and SPARQL: blast radius, path
  trace, service-to-network bridge, single points of failure, "what
  changed?", firewall block check, BGP flap, carrier blast radius, MTU
  mismatch, and stale topology.
- SHACL shapes (`shapes/agent-net-kg.shacl.ttl`) validating the sample
  data and every connector export in CI, with a deliberately-broken
  fixture that must fail.
- RDF export (`kg_builder/export.py`): any connector topology exports
  to Turtle in the ontology's terms, so live data can be validated with
  SHACL and queried with SPARQL.
- JSON-LD context (`agent-net-kg.context.jsonld`) generated from the
  ontology, so the same facts are consumable as JSON.
- Generated ontology documentation (`docs/site/`) and a comparison page
  (`docs/comparison.md`) explaining how this project relates to NetBox,
  Nautobot, Infrahub, Batfish, and Suzieq.
- GitHub Actions CI: Turtle parsing, SHACL validation, blast-radius and
  bridge smoke tests, pytest, and ruff.
- Launch kit: logo, banner, and a 60-second terminal demo GIF.
