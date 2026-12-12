# Network Topology Ontology — Guide

**Version 1.1.0 — 2026-12-09**

An ontology for adding the network layer to the knowledge graph that
troubleshooting agents already use for services and their dependencies — so
the same agents can diagnose network-layer faults without escalating to a
subject-matter expert.

> A large retailer was the original example (stores at the edge, distribution
> centers, Equinix, cloud). The ontology is industry-agnostic: the same
> classes model branches, campuses, data centers, and colo in any enterprise.

## Files

| File | What it is |
|---|---|
| `ontology.ttl` | The ontology itself (OWL/RDF Turtle): classes, relationships, properties, agent bridge layer |
| `sample-instances.ttl` | A generic enterprise ("Acme Corp") modeled end-to-end, with a live incident and the agent session that solved it |
| `troubleshooting-queries.md` | 10 ready SPARQL queries (+ Cypher for the big two) |

## The problem this solves

Troubleshooting agents are good when they have context. Given a
service-dependency graph, an agent will chase a failing service through its
dependencies and often find the root cause. But that graph stops at the
service boundary. When the fault is in the network — a flapping BGP peer, a
saturated interconnect, a firewall rule, an MTU mismatch — the agent has
nothing to traverse. It stops, and a human network SME gets paged.

This ontology adds the missing layer to the same graph, with an explicit
bridge between the two worlds:

- A **`ServiceDependency`** says checkout calls payment.
- A **`NetworkPath`** says that dependency's traffic traverses a specific
  sequence of devices and links.
- A **`ServiceEndpoint`** is the hinge: the network-reachable address of a
  service, hosted on a server, behind interfaces, behind a path.
- A **`TroubleshootingSession`** records what the agent tried — hypotheses,
  evidence, root cause, fix — so the next session starts from the last
  answer instead of from zero.

## How complex is a real enterprise topology?

Roughly **7 layers**, and the hard part is that they all interact:

```
Layer 7  Business services     checkout, payments, inventory, WMS
Layer 6  Applications          APIs, web apps, databases, DNS, CDN
Layer 5  Cloud                 AWS/Azure VPCs, Transit Gateway, cloud routers
Layer 4  Interconnection       Equinix IBX, Fabric, Direct Connect, ExpressRoute, cross-connects
Layer 3  Logical network       VRFs, VLANs, subnets, BGP, OSPF, SD-WAN overlays
Layer 2  WAN / carriers        MPLS, DIA internet, broadband, dual-ISP per site
Layer 1  Physical              routers, switches, firewalls, SD-WAN edges, APs, fiber, power
Layer 0  Agent bridge          ServiceDependency → NetworkPath → Hypothesis → Root Cause
```

A typical large enterprise: **hundreds to thousands of edge sites** (each
with SD-WAN edge, switch, firewall, APs), **several distribution centers**,
**2–3 on-prem data centers**, **2–4 Equinix metros** for cloud on-ramps,
**2–3 clouds**, **2 ISPs per site**, plus MPLS. That's easily
**50,000–200,000 graph nodes** and 3–5x that in edges — which is exactly why
it belongs in a graph, not a spreadsheet or a Visio diagram.

## The core idea

Three relationships do most of the troubleshooting work:

- **`dependsOn` (transitive)** — checkout depends on payment → VPC →
  Direct Connect → Equinix router. One query walks the whole chain.
- **`connectsTo` (symmetric)** — physical/logical adjacency between
  interfaces. Discovered via LLDP/CDP, cable records, cloud APIs.
- **`hasNetworkPath` / `traverses`** — which devices/links a service
  dependency's traffic actually uses (routing tables, flow records,
  traceroute, SD-WAN path data). This is what turns a static map into a
  troubleshooting tool, and it is the bridge the agent crosses.

Everything else (BGP sessions, firewall rules, zones, changes, alerts)
hangs off those three.

## Auto-discovery: where each fact comes from

No hand-drawn diagrams. Each class maps to a source system:

| Source | Discovers | Method | Refresh |
|---|---|---|---|
| LLDP / CDP | `connectsTo` links, neighbors | SNMP / controller API | 15 min |
| DNA Center / Meraki / CloudVision | Devices, interfaces, VLANs, clients | Controller API | 15 min |
| SD-WAN orchestrator | Tunnels, overlays, path quality | Orchestrator API | 5 min |
| AWS / Azure / GCP APIs | VPCs, subnets, TGW, Direct Connect, ExpressRoute | Cloud APIs | 15 min |
| Equinix Fabric API | Cross-connects, Fabric links, ports | Fabric API | 1 h |
| BGP (looking glass / BMP) | Peers, prefixes, AS paths | BMP feed / router telemetry | 1 min |
| IPAM (Infoblox / phpIPAM) | Subnets, IP assignments, DNS | IPAM API | 1 h |
| CMDB (ServiceNow) | Sites, owners, circuits, contracts | CMDB sync | Daily |
| NetFlow / sFlow / VPC Flow Logs | `traverses`, real traffic paths | Flow collectors | 5 min |
| Monitoring (alerts, metrics) | `Alert`, `Metric`, device/link status | Alert webhooks | Real-time |
| Change system | `ChangeEvent` — the first suspect | Change API / ITSM | Real-time |

Every fact carries `net:confidence` (0.0–1.0), `net:discoverySource`, and
`net:lastSeen`, so the graph knows what it trusts and what is stale.
LLDP-discovered links score ~0.95; flow-inferred paths ~0.6; manual CMDB
entries ~0.8. An agent reasoning over the graph needs those scores — it
should trust an LLDP link more than an inferred one when they disagree.

## How an agent troubleshoots with it

The loop, as a worked example (the sample data walks this exact path):

**Symptom: checkout latency from branch offices.**

1. **Service:** the agent starts at `CheckoutService` / `checkout-api`.
2. **Dependency:** checkout calls payment — `dep-checkout-payment`.
3. **Bridge:** the dependency is carried by `path-checkout-payment`.
4. **Hops:** firewall → SD-WAN → ISP circuit → Equinix router →
   Direct Connect → cloud router. Each hop has a `status`.
5. **Anomaly:** the Direct Connect is `degraded`, its BGP peer `flapping`.
6. **What changed:** a `ChangeEvent` (DX maintenance) is linked to the
   incident via `causedBy`.
7. **Hypothesis:** "BGP flap on Direct Connect", with `supportedBy`
   evidence (the flap alert) and a `verificationQuery` the agent runs
   to confirm.
8. **Remediation:** fail over to the ExpressRoute path; confirm the BGP
   session stabilizes.
9. **Memory:** the session, hypothesis, evidence, root cause, and fix are
   stored in the graph — the next agent starts there.

No network SME was paged. That is the whole point.

## Troubleshooting playbooks

### 1. "Checkout API can't reach the payment API"
Path trace (query 2) + bridge query (2b): list the path, check each hop's
`status`, check what changed (query 4), blast radius (query 1) to see what
else is affected. In the sample data the answer is the flapping Direct
Connect — and the fix is failing over to ExpressRoute.

### 2. "One ISP is down — which sites are affected?"
Query 7: all sites where the carrier `providesConnectivityTo` the site and
the circuit `status` is `down`. Sites with dual ISPs and SD-WAN fail over
automatically; sites with a single circuit (query 3) are the outage list.

### 3. "App works, but some transactions silently fail"
Classic MTU mismatch (query 8): a 1500-byte path meets a 1400-byte VPN tunnel
or a jumbo-frame cloud link. The graph flags differing MTU values along the
path — the kind of fault ping won't show.

## Design decisions

- **Transitive `dependsOn` and `upstreamOf`** so blast-radius and path
  queries are one hop in SPARQL/Cypher, not recursive application code.
- **Links are first-class nodes**, not just edges: a circuit has a circuit
  ID, bandwidth, SLA tier, carrier, and status — you need all of those when
  you call the ISP.
- **Security zones and firewall rules are in the graph**, so "is it the
  firewall?" is a query, not a ticket to another team.
- **Changes are nodes, linked to incidents** — most outages are caused by a
  change, and the graph should answer "what changed on this path?" in
  seconds.
- **Confidence + freshness on every fact** — a graph that can't tell you
  what it doesn't know will mislead an agent during an outage.
- **The agent's reasoning is data, not logs.** Hypotheses, evidence, root
  causes, and sessions are nodes. That is what lets the next agent learn
  from the last one.

## Loading it

- **RDF stores** (GraphDB, Stardog, Amazon Neptune): load `ontology.ttl` +
  `sample-instances.ttl` directly; run the SPARQL in
  `troubleshooting-queries.md`.
- **Neo4j**: use the `neosemantics` (n10s) plugin to import the Turtle, or
  map classes → node labels and object properties → relationships; the
  Cypher queries in the queries file work as-is.
- **Validation**: add SHACL shapes on top (e.g. "every BranchOffice must
  have ≥1 SD-WAN edge and ≥1 circuit", "every `Link` must terminate at
  exactly 2 interfaces", "every `ServiceDependency` must have exactly 1
  `NetworkPath`") — the ontology is deliberately SHACL-ready.

## What to do next

1. Pick the graph store (Neptune if you're already on AWS, Neo4j if the
   team wants Cypher, GraphDB for pure RDF/SPARQL).
2. Decide what service graph your agents use today (Backstage, ServiceNow
   CMDB, a custom KG, or nothing yet) — the bridge layer maps onto it.
3. Stand up the first two discovery feeds — the network controller
   (DNA Center/Meraki) and one cloud API — and load one real site + one
   service dependency.
4. Validate the three core queries (blast radius, path trace, bridge) against
   a known incident before rolling discovery out to all sites.
5. Tell me your real stack (controller vendor, clouds, site count, CMDB,
   and the agents' current service graph) and I'll tailor the discovery
   mappings and seed the graph with your actual topology.

---

## Architecture: how data gets in

The ontology is the schema. The code in `kg_builder/` is the system that
fills it — and the part that makes this a working project rather than a
set of documents.

```
  NetBox / Suzieq / Infrahub ─────────────────┐
  Meraki / DNA Center / SNMP-LLDP ────────────┤
  AWS / Azure / Equinix Fabric                ├─▶  connectors/  ─▶  discovery  ─▶  loader (MERGE)
  ServiceNow CMDB / BGP file / JSON file     ─┘                         │
                                                                ▼
                                              FalkorDB  or  Neo4j  (Cypher)
                                                                │
                                                                ▼
                                     queries.py ─▶ agent/troubleshoot.py
                                                      (+ optional Replicate LLM)
                                                      ▼
                                            verify.py (graph checks + Batfish)
```

**Connectors** (`kg_builder/connectors/`) each know one system: the
Meraki Dashboard API, DNA Center Intent API, AWS and Azure SDKs, the
Equinix Fabric API, SNMP LLDP walks, the ServiceNow CMDB Table API,
a BGP session file — and, since v0.2.0, **NetBox**; since v0.3.0,
**Suzieq** (observed state) and **Infrahub** (graph-native source of
truth), plus a `file` connector that loads a topology from a JSON file
and a built-in `datacenter` dataset.

### NetBox: the intended state

NetBox is the first connector to read from because it is where the
network *should* look: sites, devices, circuits, and prefixes, authored
by humans. It is read-only — the connector only GETs — and it tags
every node with `discoverySource "NetBox API"`, `confidence 0.9`, and
`lastSeen`, so the graph can show drift: what NetBox says should exist
versus what live connectors (Meraki, SNMP LLDP, AWS) actually see.

```bash
export NETBOX_URL=https://netbox.example.com
export NETBOX_TOKEN=<read-only token>
KG_CONNECTORS=netbox python -m kg_builder.cli load
```

`NETBOX_SITE` limits discovery to one site slug. Devices are labeled
by their NetBox role (router, switch, firewall, ...); circuits become
`Link` nodes with their provider as a `Carrier` that
`providesConnectivityTo` the site; circuit terminations wire up
`usesCircuit` and `terminatesAt`.

### Service graphs: Backstage, ServiceNow CMDB, and your own KG

The network connectors bring devices and links. The service graph —
which services exist and which depends on which — comes from the
system that already knows it:

- **Backstage** (`backstage`): the software catalog. Systems become
  `BusinessService`, Components become service nodes by type, APIs
  become `ServiceEndpoint`s, and `dependsOn` / `consumesApis`
  (resolved through the providing Component) become `dependsOn`
  relationships.
- **ServiceNow CMDB** (`servicenow`): `cmdb_ci_service` and
  `cmdb_ci_appl` become `BusinessService` / `BusinessApplication`,
  and `cmdb_rel_ci` relationships become `dependsOn` (direction from
  the relationship type name) or `runsOn` (an application on a
  server — the hosting the bridge uses).
- **Your own KG** (`custom-kg`): a JSON export of your graph plus a
  YAML mapping file that says what your labels and relationship types
  mean. This is the adapter for a service graph you built yourself.

All three produce the same thing, and the bridge builder
(`kg_builder/bridge.py`, which runs at the end of discovery) joins
each dependency to a network path when both services have a resolvable
hosting device and a path exists between them. See
`docs/service-graphs.md` for the full mapping tables and the worked
example in `tests/fixtures/`.

NetBox says what the network should look like; Suzieq says what it
does look like, right now, timestamped. The `suzieq` connector reads
the Suzieq REST API v2 (`SUZIEQ_URL`, `SUZIEQ_API_KEY`) for the
`device`, `interfaces` and `bgp` tables, and turns them into
`NetworkDevice`, `Interface` and `BGPPeer` nodes with `discoverySource
"Suzieq API"`, `confidence 0.95`, and `lastSeen` from each row's
timestamp. A BGP session that is `NotEstd` in Suzieq is a `down` peer
in the graph — the same fact the agent's BGP-flap hypothesis cites.
That is the drift check in practice: NetBox says the circuit exists,
Suzieq says the session is down.

### LibreNMS: the small and medium network's observer

LibreNMS is the open-source monitoring most small and medium networks
already run: it polls devices over SNMP and keeps device state,
interface state, BGP sessions, and active alerts. The `librenms`
connector reads its REST API v0 (`LIBRENMS_URL`, `LIBRENMS_TOKEN`,
created in the LibreNMS web UI under `/api-access/`) — `GET
/api/v0/devices`, `GET /api/v0/ports`, `GET /api/v0/bgp`, `GET
/api/v0/alerts?state=1` — and turns them into `NetworkDevice`,
`Interface`, `BGPPeer`, and `Alert` nodes with `discoverySource
"LibreNMS API"`. Port speed comes from `ifHighSpeed` (Mbps) with a
fallback to `ifSpeed` in bps; a BGP session that is not
`established` is a `down` peer. LibreNMS does not report a device
role, so devices land as plain `NetworkDevice`. See
[`docs/tiers.md`](tiers.md) for where LibreNMS fits and which
telemetry types are still missing a connector.

### Infrahub: the graph-native source of truth

The `infrahub` connector reads Infrahub's GraphQL API
(`INFRAHUB_URL`, `INFRAHUB_API_TOKEN`, `INFRAHUB_BRANCH`, default
`main`) for `InfraDevice` nodes with their interfaces and IP addresses.
Devices are labeled by role; interfaces carry `speedMbps` and
`description`; IPs become `IPAddress` nodes linked by `hasIPAddress`.
It is the mapping for teams whose source of truth is already a graph:
Infrahub owns the inventory, agent-net-kg owns the agent-consumable
layer on top of it (the bridge, the hypotheses, the verification).

### MCP server: the graph as tools

`kg_builder/mcp_server.py` exposes the queries as MCP tools, so an AI
assistant can ask the graph instead of reading the docs:

```bash
pip install -e ".[mcp]"
KG_BACKEND=memory KG_CONNECTORS=demo kg-mcp
```

Tools: `blast_radius`, `bridge_path`, `bgp_flaps`, `spof`,
`what_changed`, `troubleshoot`, `verify_failover`. The server loads
discovery at startup for the memory backend and queries the live graph
for FalkorDB/Neo4j.

### Demo deployment: the live demo on Render

The demo deployment puts the same MCP server and the same queries on
the public internet, so anyone can try the agent without installing
anything. One container, one front-end, no database:

- **MCP server, remote** — `kg_builder/demo_app.py` serves the MCP
  server over Streamable HTTP (`stateless_http=True`, no session
  affinity — what a single-instance free host wants) at `/mcp`, plus a
  thin read-only JSON API for the front-end: `GET /api/health`,
  `POST /api/troubleshoot` (`{"symptom": "..."}`),
  `GET /api/blast-radius?id=<node id>`, `GET /api/graph` (capped at
  2000 nodes / 5000 relationships). The demo runs the rule-based agent
  only — no LLM key is needed or read — on the memory backend with all
  three sample datasets. The stdio server is unchanged: `kg-mcp` with
  no flags still runs stdio, and the MCP Registry entry stays stdio.
- **Hosting** — Render Free web service `agent-net-kg-demo`
  (`render.yaml` Blueprint, `plan: free`, Docker from the repo's
  `Dockerfile`, health check `/api/health`). Free limits: 512 MB RAM,
  0.1 CPU, 750 instance hours/month, no card, no expiry, GitHub OAuth
  signup. The service **sleeps after 15 minutes without traffic**; the
  next request takes about a minute to wake.
- **Image** — `.github/workflows/deploy.yml` builds the image and
  pushes it to GHCR as `ghcr.io/sangeeth-talluri/agent-net-kg:demo`
  and `:latest` on every push to main. Render deploys straight from
  the repo's Dockerfile (auto-deploy on push), so the GHCR image is a
  backup pull target, not the deploy path. A GHCR package published
  from a public repo defaults to **private**: the repo owner must flip
  it to public once, in the package settings at
  https://github.com/Sangeeth-Talluri/agent-net-kg/packages.
- **Front-end** — `docs/site/demo.html` on GitHub Pages: a
  troubleshoot form (try "checkout latency", "campus wifi slow",
  "order service down"), a graph explorer, and a blast-radius lookup
  (try `link:dx-ash-10g`). It points at the deployed API through one
  line at the top of its script:
  `const DEMO_API_BASE = "https://agent-net-kg-demo.onrender.com";`
  — currently `""`, so on GitHub Pages it shows "Demo API not
  configured" until the Render service exists; served locally it
  defaults to the local demo API at `http://127.0.0.1:8000`.
- **Environment variables** — `KG_BACKEND` (default `memory`),
  `KG_CONNECTORS` (default `demo,campus,datacenter`), `PORT` (default
  `8000`, set by Render), `KG_TRANSPORT` (`http` by default in the
  image; `stdio` runs the plain MCP server instead — that is what the
  llm-on-a-stick service sets, so it is unaffected).
- **Run the demo locally** — `pip install -e ".[http]"`, then
  `KG_BACKEND=memory KG_CONNECTORS=demo,campus,datacenter PORT=8000
  python -m kg_builder.demo_app` (equivalents: `kg-demo`, or
  `kg-mcp --http`). Serve the front-end from `docs/site/` on another
  port, e.g. `python -m http.server 8080`, and open
  `http://localhost:8080/demo.html` — the page defaults to the local
  demo API at `http://127.0.0.1:8000`.

**Status: live since Dec 10, 2026.** The Render service
(`agent-net-kg-demo`, created from `render.yaml` by the repo owner)
serves the MCP endpoint and demo API at
`https://agent-net-kg-demo.onrender.com`, the GHCR image is public,
and the demo page on the docs site points at it. Render Free sleeps
after 15 min idle, so the first visit after a quiet spell takes
about a minute to wake.

### Verification: check the fix before trusting it

An agent that recommends a failover should prove the failover is safe
before anyone acts on it. Two layers, in `kg_builder/verify.py`:

1. **Graph verification** (`verify_failover`, no external system):
   the target must exist, be healthy, be a link, and not depend on the
   failing node. Run it from the CLI — `kg-troubleshoot "checkout
   latency" --verify`, or `python -m kg_builder.cli query --type
   verify --id link:dx-ash-10g --target link:er-ash-10g` — or as the
   `verify_failover` MCP tool.
2. **Batfish verification** (`BatfishVerifier`, optional `batfish`
   extra): snapshot the current configs as `base`, apply the proposed
   change to a copy as `candidate`, and run
   `differentialReachability` on both. It proves the change will not
   break reachability *in the model*. Batfish models configs, not live
   state — it will not catch a flapping link or a dying optic, and a
   Batfish pass is never proof the network is healthy.

### Change impact: what breaks if we change this

Verification checks a proposed fix. Change impact asks the question
*before* the change: if we take this link, device, or circuit down —
maintenance, a migration, a decommission — what breaks, and is there
another way? `kg_builder/impact.py` reads the blast radius of the
changed nodes (the affected services), finds the service dependencies
whose network path runs through a changed node, and checks each
against the healthy cloud interconnects that do not depend on the
change. Run it from the CLI — `python -m kg_builder.cli query
--type change-impact --id link:dx-ash-10g` (several nodes,
comma-separated) — or as the `change_impact` MCP tool. Verdicts:
`no service impact`, `mitigated` (every affected dependency has a
failover candidate), `blocking` (a service is affected and some
dependency has no way around), or `service impact, no modeled path`
(services are affected but the bridge has no path to check — the
impact is real, the route is not modeled, and the answer says so
instead of guessing). The benchmark scores it as task 16 (16/16).

### SPARQL playground

Prefer RDF tooling? `docker compose --profile sparql up -d fuseki`
starts Apache Jena Fuseki, `python scripts/load_sparql.py` loads the
exported topology, and the 12 queries in `sparql/queries/` run against
it — from the Fuseki UI, the YASGUI page at
`docs/site/sparql.html`, or curl. See `sparql/README.md`.

### Second and third datasets and the benchmark

The campus dataset (`sample-instances-campus.ttl`, connector `campus`)
is a small campus with a ground-truth single point of failure: one WAN
circuit, one ISP. The SPOF query returns it; Acme returns none. The
data-center dataset (`sample-instances-datacenter.ttl`, connector
`datacenter`) is two data centers with a spine-leaf fabric, an MPLS
backbone between them, and a branch on a single MPLS circuit — the only
SPOF. The scored benchmark (`scripts/run_benchmark.py`,
`BENCHMARKS.md`) runs the queries against ground truth on all three
datasets — 16/16 exact (as of v0.3.4).

### LinkML, YANG, and security

- **LinkML** (`linkml/`): the schema is generated from `ontology.ttl`
  (`scripts/gen_linkml_schema.py`), so the ontology stays the source of
  truth and LinkML gives JSON Schema and a JSON-LD context for free.
  CI fails if the generated files drift.
- **YANG/NMOP** (`docs/yang-mapping.yaml`): every ontology term mapped
  to its YANG module and path, or marked as having no YANG equivalent.
  YANG describes device config and state; the ontology describes
  topology plus the agent reasoning layer above it.
- **Security** (`SECURITY.md`): credentials come from environment
  variables only, connectors are read-only by default, the MCP server
  speaks stdio with no network port, and Docker Compose binds
  localhost only. DNA Center TLS verification is on by default.

**Connectors** (`kg_builder/connectors/`) each know one system: the
Meraki Dashboard API, DNA Center Intent API, AWS and Azure SDKs, the
Equinix Fabric API, SNMP LLDP walks, the ServiceNow CMDB Table API, and
a BGP session file. Each returns the same normalized `Topology` — nodes
with globally unique ids (`device:sdwan-101`, `link:dx-ash-10g`) and
typed relationships — so the same device seen by two sources merges into
one node.

**Discovery** (`kg_builder/discovery.py`) runs the connectors named in
`KG_CONNECTORS` (default: `demo`, the built-in fictional enterprise)
and merges their topologies, deduplicating by node id.

**Loader** (`kg_builder/loader.py`) writes everything with Cypher
`MERGE`, so loading is idempotent: run it on a schedule and the graph
converges on reality instead of duplicating it. Relationships whose
endpoint hasn't been discovered yet are skipped, not crashed on.

**Store** (`kg_builder/store.py`) is one interface with two backends —
FalkorDB (default, one Docker container) and Neo4j — both Cypher, so
the queries and the agent run unchanged on either.

**Queries** (`kg_builder/queries.py`) are the 10 troubleshooting
queries as Cypher: blast radius, service path, the bridge query,
single points of failure, "what changed?", firewall rules, BGP flaps,
carrier blast radius, MTU mismatch, stale nodes, agent sessions.

**Agent** (`agent/troubleshoot.py`) is rule-based: symptom → service →
dependency chain → bridge → hop health → what changed → hypotheses →
recommended action. Every conclusion cites the graph rows behind it.
`agent/llm.py` adds an optional hosted-LLM summary on top — Replicate
by default (`REPLICATE_API_TOKEN`), or Gemini (`GEMINI_API_KEY`, via
`LLM_PROVIDER=gemini` or `--llm-provider gemini`); the agent works
without it.

**Tests** (`tests/`) run with no database at all — an in-memory fake
store proves the mapping, the loader's Cypher, and the agent's
reasoning end to end. `python -m pytest tests/ -q`.

To run it live: `docker compose up -d falkordb`, `pip install -e
".[falkor]"`, `python -m kg_builder.cli load --connectors demo`,
`python -m agent.troubleshoot "checkout latency"`.
