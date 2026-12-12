<p align="center">
  <img src="docs/assets/banner.png" alt="A glowing network path crossing a mesh of connected nodes, from a server to a router" width="100%">
</p>

<p align="center">
  <img src="docs/assets/logo.webp" alt="agent-net-kg logo — a glowing network constellation with a magnifying glass over one link" width="160">
</p>

<h1 align="center">agent-net-kg</h1>

<p align="center">
  <strong>Give your troubleshooting agents the network layer.</strong>
</p>

<p align="center">
  <a href="https://github.com/Sangeeth-Talluri/agent-net-kg/stargazers"><img src="https://img.shields.io/github/stars/Sangeeth-Talluri/agent-net-kg?style=social" alt="GitHub stars"></a>
  <a href="https://github.com/Sangeeth-Talluri/agent-net-kg/actions/workflows/validate.yml"><img src="https://github.com/Sangeeth-Talluri/agent-net-kg/actions/workflows/validate.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT">
  <img src="https://img.shields.io/badge/python-3.10%2B-blue.svg" alt="Python 3.10+">
</p>

<p align="center">
  <strong><a href="https://sangeeth-talluri.github.io/agent-net-kg/demo.html">Live demo — try it in your browser, no install</a></strong>
  · <a href="https://agent-net-kg-demo.onrender.com/">Demo API + MCP endpoint</a>
  · <a href="https://sangeeth-talluri.github.io/agent-net-kg/">Docs</a>
</p>

---

> **2am. Checkout is slow. Your agent found the failing service — then hit the network layer, had nothing to traverse, and paged a human.**
>
> This project fixes that.

Troubleshooting agents are good — *when they have context*. Give an agent a
service-dependency graph and it will chase a failing service through its
dependencies and often find the root cause.

But that graph stops at the service boundary. The moment the real fault is
one layer down — a flapping BGP peer, a saturated Direct Connect, a firewall
rule, an MTU mismatch — the agent has nothing to traverse. It stops, and a
network SME gets paged.

**agent-net-kg puts the network layer into the same knowledge graph the
agents already use.** Same graph, one more layer — so the agent that found
"checkout is slow because payment is slow" can keep going: *payment is slow
because the path to it crosses a degraded Direct Connect whose BGP session
is flapping after yesterday's maintenance.* No SME required.

## This is a working system, not just docs

An ontology, a real ingestion pipeline, a graph database, and an agent —
running in 4 commands:

```bash
docker compose up -d falkordb        # or: docker compose --profile neo4j up -d neo4j
pip install -e ".[falkor]"            # or ".[neo4j]"
python -m kg_builder.cli load --connectors demo
python -m agent.troubleshoot "checkout latency"
```

```
Symptom: checkout latency
Service: svc:checkout
  - hypothesis: Degraded link link:dx-ash-10g (degraded) on the path
  - hypothesis: BGP peer bgp:eqx-aws flapping on device:eqx-router-01 (prefix prefix:aws-prod)
  - hypothesis: Recent change change:dx-maint on the path
Recommended: Fail over from link:dx-ash-10g to healthy interconnect link:er-ash-10g, then confirm the dependency path recovers.
```

![Demo: the four commands, and the agent finding the root cause](docs/assets/demo.gif)

Prefer a narrated version? The [demo video](docs/assets/demo.mp4)
(91 seconds) walks through the same four commands with voiceover —
the terminal recording looped under the narration, script in
[`docs/assets/demo-narration.txt`](docs/assets/demo-narration.txt).

No Docker? The same demo runs with zero infrastructure — the memory
backend answers the pipeline's own queries in-process:

```bash
KG_BACKEND=memory KG_CONNECTORS=demo python -m agent.troubleshoot "checkout latency"
```

Add `--verify` and the agent checks its own failover recommendation
against the graph before trusting it (target exists, healthy, a link,
independent of the failing node). The memory backend loads in-process,
so a separate `load` command only lives in that process — use `query`
or `kg-troubleshoot`, which load in-process.

## Live demo

Try the agent without installing anything: a public demo is live,
hosted on Render Free with the front-end on GitHub Pages.

- **Demo page** — [demo.html](https://sangeeth-talluri.github.io/agent-net-kg/demo.html):
  a troubleshoot form, a graph explorer over all three sample
  datasets, and a blast-radius lookup.
- **MCP endpoint** — `https://agent-net-kg-demo.onrender.com/mcp`
  (Streamable HTTP, stateless): the same 8 tools as `kg-mcp`, plus a
  thin read-only API at `/api/health`, `/api/troubleshoot`,
  `/api/blast-radius`, and `/api/graph`.

The demo went live on Dec 10, 2026. Render Free sleeps after 15 min
idle, so the first visit after a quiet spell takes about a minute to
wake. Full details: [`docs/guide.md`](docs/guide.md#demo-deployment-the-live-demo-on-render).

## How data gets in

```mermaid
flowchart LR
    A[Meraki / DNA Center / SNMP-LLDP] --> D[Discovery]
    B[AWS / Azure / Equinix Fabric] --> D
    C[ServiceNow CMDB / BGP file / JSON file] --> D
    N[NetBox / Suzieq / Infrahub] --> D
    D --> E[Normalized Topology]
    E --> F[Loader: idempotent Cypher MERGE]
    F --> G[(FalkorDB or Neo4j)]
    G --> H[Troubleshooting queries]
    H --> I[Agent: rule-based, optional Replicate LLM]
    I --> V[Verify: graph checks + Batfish]
```

Connectors pull from the systems you already have; the loader MERGEs them
into the graph every run, so it converges on reality instead of
duplicating it. Every fact carries a confidence score, a discovery source,
and a `lastSeen` timestamp.

**Service graphs.** The network is half the story; the other half is
which services depend on which. The `backstage`, `servicenow` and
`custom-kg` connectors bring the service graph — from the Backstage
catalog, from ServiceNow CMDB business services and relationships, or
from a knowledge graph you built yourself (a JSON export plus a
mapping file that says what your labels mean). All three produce the
same thing (service nodes + `dependsOn`), and the bridge builder
(`kg_builder/bridge.py`) joins each dependency to a network path when
both services have a resolvable hosting device. See
[`docs/service-graphs.md`](docs/service-graphs.md).

| Connector | Source | Needs |
|---|---|---|
| `demo` | Built-in fictional enterprise | Nothing — always works |
| `meraki` | Cisco Meraki Dashboard API | `MERAKI_API_KEY` |
| `dna_center` | Cisco DNA Center Intent API | `DNAC_HOST`, `DNAC_USERNAME`, `DNAC_PASSWORD` |
| `aws` | VPCs, subnets, Transit Gateway, Direct Connect | AWS creds, `AWS_REGION` |
| `azure` | VNets, ExpressRoute, gateways | `AZURE_SUBSCRIPTION_ID`, `az login` |
| `equinix` | Equinix Fabric connections + ports | `EQUINIX_CLIENT_ID`, `EQUINIX_CLIENT_SECRET` |
| `snmp_lldp` | LLDP neighbors via SNMP | `KG_SNMP_HOSTS`, `SNMP_COMMUNITY`, `snmpwalk` |
| `servicenow` | CMDB (`cmdb_ci`) | `SERVICENOW_INSTANCE`, user, password |
| `bgp` | BGP sessions from a JSON file | `KG_BGP_FILE` |
| `netbox` | NetBox source of truth: sites, devices, circuits, prefixes | `NETBOX_URL`, `NETBOX_TOKEN` (read-only) |
| `suzieq` | Suzieq observed state: devices, interfaces, BGP (timestamped) | `SUZIEQ_URL`, `SUZIEQ_API_KEY` |
| `librenms` | LibreNMS observed state: devices, interfaces, BGP, active alerts | `LIBRENMS_URL`, `LIBRENMS_TOKEN` |
| `zabbix` | Zabbix monitoring: hosts, interfaces, interface metrics, active problems | `ZABBIX_URL`, `ZABBIX_TOKEN` (API token, Bearer) |
| `infoblox` | Infoblox NIOS WAPI: networks, used IPv4 addresses, host records (authoritative IPAM/DNS) | `INFOBLOX_URL`, `INFOBLOX_USERNAME`, `INFOBLOX_PASSWORD`; optional `INFOBLOX_WAPI_VERSION` (default `2.12`), `INFOBLOX_NETWORK_VIEW`, `INFOBLOX_VERIFY_TLS` |
| `phpipam` | phpIPAM REST API: sections, subnets, addresses, VLANs, VRFs, devices (the free IPAM) | `PHPIPAM_URL`, `PHPIPAM_APP_ID`, plus `PHPIPAM_TOKEN` (static app token) or `PHPIPAM_USERNAME` + `PHPIPAM_PASSWORD`; optional `PHPIPAM_VERIFY_TLS` |
| `f5` | F5 BIG-IP LTM via iControl REST: virtual servers (VIPs), pools, pool members/nodes — the service-to-backend edge | `F5_URL`, `F5_USERNAME`, `F5_PASSWORD` (token auth); optional `F5_VERIFY_TLS` |
| `aci` | Cisco ACI via APIC REST: fabric nodes (spines/leaves/controllers), tenants, application profiles, EPGs, contracts (consumer → provider), VRFs/bridge domains, endpoints with leaf attachment | `APIC_URL`, `APIC_USERNAME`, `APIC_PASSWORD` (token auth); optional `APIC_VERIFY_TLS` |
| `nsx` | VMware NSX via the Policy API: Tier-0/Tier-1 gateways with interfaces, segments (subnets merge with IPAM prefixes), groups, distributed firewall policies/rules (ALLOW = zone dependency), load balancer virtual servers/pools/members — desired state, no invented status | `NSX_URL`, `NSX_USERNAME`, `NSX_PASSWORD` (Basic auth, read-only/Auditor user); optional `NSX_DOMAIN`, `NSX_VERIFY_TLS` |
| `vmanage` | Cisco SD-WAN via the vManage REST API: WAN edges, vSmart/vBond/vManage controllers, sites, BFD overlay tunnels between edges, control connections to controllers, active alarms | `VMANAGE_URL`, `VMANAGE_USERNAME`, `VMANAGE_PASSWORD` (session + XSRF token auth, read-only user); optional `VMANAGE_VERIFY_TLS` |
| `oxidized` | Oxidized config backup via oxidized-web: backed-up devices (role from model where unambiguous), groups as sites, management IPs, config version history as ChangeEvents — config text and node vars (credentials) never pulled, backup outcome described, never invented device status | `OXIDIZED_URL`; optional `OXIDIZED_USERNAME` + `OXIDIZED_PASSWORD` (reverse-proxy Basic auth — oxidized-web itself has no auth), `OXIDIZED_VERSION_LIMIT` (default `20`, `0` disables), `OXIDIZED_VERIFY_TLS` |
| `unifi` | Ubiquiti UniFi Network via the official Integration API: sites, gateways/switches/APs, VLANs, firewall zones/policies, connected clients with uplink device | `UNIFI_URL`, `UNIFI_API_KEY`; optional `UNIFI_VERIFY_TLS` |
| `aruba_central` | HPE Aruba Central (Classic) via the REST API Gateway monitoring APIs: sites, APs (with radios)/switches/gateways, wired + wireless clients with associated device, open alerts | `ARUBA_CENTRAL_BASE_URL` (regional API gateway) plus `ARUBA_CENTRAL_ACCESS_TOKEN`, or `ARUBA_CENTRAL_CLIENT_ID` + `ARUBA_CENTRAL_CLIENT_SECRET` + `ARUBA_CENTRAL_REFRESH_TOKEN` |
| `panos` | Palo Alto PAN-OS firewall: firewall, interfaces, zones, security + NAT rules, IPSec tunnels | `PANOS_URL`, `PANOS_API_KEY`, `PANOS_VSYS` (default `vsys1`) |
| `fortigate` | Fortinet FortiGate firewall: firewall, interfaces, zones, firewall policies with hit counts, IPSec tunnels | `FORTIGATE_URL`, `FORTIGATE_API_KEY`, `FORTIGATE_VDOM` (default `root`) |
| `opnsense` | OPNsense firewall: firewall, interfaces, filter rules, outbound NAT rules, WireGuard peers | `OPNSENSE_URL`, `OPNSENSE_API_KEY`, `OPNSENSE_API_SECRET` |
| `fmc` | Cisco Firepower Management Center: managed FTD firewalls, interfaces, zones, access policies and rules, NAT rules, static routes, BGP peers, site-to-site VPN topologies | `FMC_URL`, `FMC_USERNAME`, `FMC_PASSWORD` |
| `checkpoint` | Check Point Management API: gateways, interfaces, access + NAT rulebases, VPN communities | `CHECKPOINT_URL`, `CHECKPOINT_USER`, `CHECKPOINT_PASSWORD`, `CHECKPOINT_PACKAGE` (optional), `CHECKPOINT_LAYER` (default `Network`) |
| `pfsense` | pfSense firewall via the community REST API v2: firewall, interfaces, gateways, firewall rules, NAT rules, static routes, IPsec SAs, WireGuard tunnels | `PFSENSE_URL`, `PFSENSE_API_KEY` |
| `juniper_srx` | Juniper SRX via the Junos REST API (RPC over HTTPS): firewall, interfaces, security zones, security policies, NAT rules, IPsec VPNs, static routes, BGP neighbours | `JUNIPER_SRX_URL` (e.g. `https://srx:3443`), `JUNIPER_SRX_USERNAME`, `JUNIPER_SRX_PASSWORD` (read-only user; REST service must be enabled on the device); optional `JUNIPER_SRX_VERIFY_TLS` |
| `sophos` | Sophos Firewall (SFOS 23+) via the local REST API: firewall, interfaces, zones, firewall rules, NAT rules, IPsec connections | `SOPHOS_URL` (e.g. `https://fw:4444`), `SOPHOS_API_KEY` (per-administrator key from Administration > API access; SFOS 23.0+ only — pre-23 XML API not covered); optional `SOPHOS_VERIFY_TLS` |
| `kentik` | Kentik flow observability via the V5 Admin + Query APIs: sites, registered devices + interfaces, one bounded top-flow query as FlowRecord + Metric between IP/AS endpoints — observed traffic, no invented health | `KENTIK_AUTH_EMAIL`, `KENTIK_API_TOKEN`; optional `KENTIK_API_URL` (EU cluster), `KENTIK_FLOW_WINDOW_SECONDS` (default `3600`), `KENTIK_TOP_FLOWS` (default `25`, API max 40), `KENTIK_MAX_DEVICES` (default `200`) |
| `sonicwall` | SonicWall firewall via the SonicOS REST API: firewall, interfaces with live link status, zones, access / security rules, NAT policies, site-to-site VPN policies — config mode never taken, session always logged out | `SONICWALL_URL`, `SONICWALL_USERNAME`, `SONICWALL_PASSWORD` (SonicOS API module + HTTP Basic auth must be enabled on the box; one concurrent API session); optional `SONICWALL_VERIFY_TLS` |
| `thousandeyes` | ThousandEyes synthetic monitoring via API v7: agents, tests, bounded network + path-vis results as measured paths (hop IPs/prefixes/ASes, per-hop RTT, end-to-end latency/loss/jitter), active alerts — alert/path overlay, not inventory, no invented device health | `THOUSANDEYES_API_TOKEN` (OAuth2 bearer token); optional `THOUSANDEYES_API_URL`, `THOUSANDEYES_ACCOUNT_GROUP_ID`, `THOUSANDEYES_WINDOW` (default `1h`), `THOUSANDEYES_MAX_TESTS` (default `10`), `THOUSANDEYES_MAX_RESULTS` (default `50`), `THOUSANDEYES_MAX_PATH_DETAILS` (default `10`) |
| `ise` | Cisco ISE via ERS + MnT: NADs at their location groups, endpoint identity groups + TrustSec SGTs as security zones, authorization profiles, bounded active sessions on their NAD/group — identity/policy context, shared secrets never read, no invented status | `ISE_URL`, `ISE_USERNAME`, `ISE_PASSWORD` (ERS enabled, ERS Operator/Admin role); optional `ISE_MNT_URL`, `ISE_MAX_SESSIONS` (default `500`, `0` disables sessions), `ISE_VERIFY_TLS` |
| `prtg` | Paessler PRTG via the HTTP API: groups as Sites, devices with host IPs, bounded sensor pull as Metrics, alarm-state sensors (Down/Warning/Unusual/Down-Acknowledged/Down-Partial) as Alerts — paused is not down, unknown is not up | `PRTG_URL` + `PRTG_API_TOKEN` (or `PRTG_USERNAME` + `PRTG_PASSHASH`; read-only user, HTTPS — credentials ride in the query string); optional `PRTG_MAX_SENSORS` (default `5000`), `PRTG_VERIFY_TLS` |
| `ris_live` | RIPE RIS Live real-time BGP stream: announcements/withdrawals from one route collector, bounded by duration and a max UPDATE count | Nothing — keyless; `RIS_LIVE_RRC` (default `rrc00`), `RIS_LIVE_PREFIX` / `RIS_LIVE_PEER` (optional), `RIS_LIVE_DURATION` (default `60`), `RIS_LIVE_MAX_UPDATES` (default `200`); needs the optional `ris-live` extra (`websocket-client`) |
| `atlas` | RIPE Atlas public measurements: traceroute results over REST + live ping stream, verifying NetworkPath against measured hops and RTTs | Nothing — keyless, read-only; `ATLAS_MEASUREMENT` (default `5001`), `ATLAS_PING_MEASUREMENT` (default `1001`), `ATLAS_START` / `ATLAS_STOP` (optional, default last 24h), `ATLAS_STREAM_SECONDS` (default `30`, 0 disables the stream), `ATLAS_MAX_RESULTS` (default `100`); streaming needs the optional `ris-live` extra (`websocket-client`, shared with `ris_live`) |
| `internet_intel` | PeeringDB + CAIDA AS Rank + IHR enrichment for one ASN: IX memberships, AS rank + customer cone, hegemony metrics, disconnection alerts | Nothing — keyless, read-only; `INTERNET_INTEL_ASN` (default `15169`), `INTERNET_INTEL_IX` (default `1`, Equinix Ashburn), `INTERNET_INTEL_MAX_MEMBERS` (default `200`) |
| `infrahub` | Infrahub graph-native source of truth: devices, interfaces, IPs | `INFRAHUB_URL`, `INFRAHUB_API_TOKEN` |
| `backstage` | Backstage software catalog: Systems, Components, APIs, Resources → the service graph | `BACKSTAGE_URL`, `BACKSTAGE_TOKEN` (optional) |
| `custom-kg` | Your own service graph from a JSON file + a mapping file | `KG_SERVICE_GRAPH`, `KG_SERVICE_MAPPING` |
| `campus` | Built-in second dataset: a small campus with a known SPOF | Nothing — always works |
| `datacenter` | Built-in third dataset: two DCs, spine-leaf + MPLS, a branch SPOF | Nothing — always works |
| `file` | A topology from a JSON file (fixtures, one-off imports, canaries) | `KG_TOPOLOGY_FILE` |

Enable them with `KG_CONNECTORS=demo,meraki,aws,equinix`. Each connector is
independent — start with one, add the rest as you go. The full market
map — 50 network and firewall tools, what read-only API each exposes,
and the order to build the next connectors in — is in
[`docs/connectors.md`](docs/connectors.md).

## Backends

| Backend | How to run | When to pick it |
|---|---|---|
| **FalkorDB** (default) | `docker compose up -d falkordb` | Demos, agents, edge — one tiny container, Cypher |
| **Neo4j** | `docker compose --profile neo4j up -d neo4j`, `KG_BACKEND=neo4j` | Teams already on Neo4j, Browser UI, Graph Data Science |
| **Memory** | `KG_BACKEND=memory` | Zero-infrastructure demo and tests — no database at all |

Both database backends speak Cypher; the loader, queries, and agent run unchanged on all three.

## How an agent uses it

```mermaid
flowchart LR
    A[Symptom: checkout latency] --> B[Service: checkout-api]
    B --> C[Dependency: checkout → payment]
    C --> D[Network path]
    D --> E[Hop health: Direct Connect degraded]
    E --> F[What changed: DX maintenance]
    F --> G[Hypothesis: BGP flap]
    G --> H[Verify + fail over]
```

Every step is a graph traversal. The session — hypotheses, evidence, root
cause, fix — is stored back in the graph, so the next agent facing the same
symptom starts from the last answer instead of from zero. Add `--llm` to
`kg-troubleshoot` for a natural-language summary from a hosted LLM —
Replicate by default (`REPLICATE_API_TOKEN`), or Gemini with
`--llm-provider gemini` (`GEMINI_API_KEY`); the rule-based agent
works without it.

Add `--verify` and the agent checks its failover recommendation against
the graph before trusting it. For a proposed config change, the Batfish
path (`kg_builder/verify.py`) proves the change will not break
reachability in the model — Batfish models configs, not live state, so
it never proves the network is healthy, only that the change is safe
in the model. The MCP server exposes the same verification as a tool
(`verify_failover`).

## Try the queries directly

```bash
python -m kg_builder.cli query --type blast-radius --id link:dx-ash-10g
python -m kg_builder.cli query --type bridge --id dep:checkout-payment
python -m kg_builder.cli query --type bgp-flaps
python -m kg_builder.cli query --type spof
python -m kg_builder.cli query --type verify --id link:dx-ash-10g --target link:er-ash-10g
```

All 10 queries (SPARQL + Cypher) are in
[`troubleshooting-queries.md`](troubleshooting-queries.md).

## SPARQL playground

Prefer SPARQL over Cypher? Run the same queries against a Fuseki
endpoint, with a YASGUI page that has all 12 queries preloaded:

```bash
docker compose --profile sparql up -d fuseki
python scripts/load_sparql.py
```

Then open http://localhost:3030, or the
[YASGUI page](https://sangeeth-talluri.github.io/agent-net-kg/sparql.html).
See [`sparql/README.md`](sparql/README.md) for curl examples.

## MCP server — the graph as tools

Give your AI assistant the graph directly. The MCP server exposes the
queries as tools (`blast_radius`, `bridge_path`, `bgp_flaps`, `spof`,
`what_changed`, `troubleshoot`, `verify_failover`, `change_impact`)
over stdio:

```bash
pip install -e ".[mcp]"
KG_BACKEND=memory KG_CONNECTORS=demo kg-mcp
```

Add it to your MCP client config as a stdio server running `kg-mcp`
with `KG_BACKEND`/`KG_CONNECTORS` set. For a live graph, point it at
FalkorDB or Neo4j and your real connectors instead of `demo`.

The server is listed in the [MCP Registry](https://registry.modelcontextprotocol.io/)
(`io.github.Sangeeth-Talluri/agent-net-kg`, see [`server.json`](server.json))
once the package is published on PyPI; until then the entry is prepared
but not published. See [`docs/mcp-registry.md`](docs/mcp-registry.md).

<!-- mcp-name: io.github.Sangeeth-Talluri/agent-net-kg -->

## What's inside

| Path | What it is |
|---|---|
| [`ontology.ttl`](ontology.ttl) | The ontology — 8 layers, agent bridge included (694 triples) |
| [`agent-net-kg.context.jsonld`](agent-net-kg.context.jsonld) | JSON-LD context generated from the ontology — the same facts as JSON |
| [`shapes/agent-net-kg.shacl.ttl`](shapes/agent-net-kg.shacl.ttl) | SHACL shapes: required properties and valid values, enforced in CI |
| [`kg_builder/`](kg_builder/) | Config, stores (FalkorDB/Neo4j/memory), loader, queries, discovery, RDF export, MCP server, verification |
| [`kg_builder/connectors/`](kg_builder/connectors/) | One connector per source system — now including NetBox, Suzieq, Infrahub, LibreNMS, PAN-OS |
| [`agent/`](agent/) | Rule-based troubleshooting agent + optional Replicate/Gemini LLM |
| [`sample-instances.ttl`](sample-instances.ttl) | The demo enterprise as RDF (same data the demo connector builds) |
| [`sample-instances-campus.ttl`](sample-instances-campus.ttl) | Second dataset: a small campus with a ground-truth single point of failure |
| [`sample-instances-datacenter.ttl`](sample-instances-datacenter.ttl) | Third dataset: two data centers, spine-leaf + MPLS, a branch SPOF |
| [`sparql/`](sparql/) | SPARQL playground: the 12 queries as `.rq` files + Fuseki setup |
| [`BENCHMARKS.md`](BENCHMARKS.md) | Scored benchmark — the queries against ground truth across all three datasets plus the custom-KG bridge and change impact (16/16) |
| [`docs/tiers.md`](docs/tiers.md) | Which tools large, medium, and small companies use, which telemetry each kind produces, and what the graph is for beyond troubleshooting (change impact, isolation, drift) |
| [`docs/connectors.md`](docs/connectors.md) | The full connector map: 50 network and firewall tools, each one's read-only API and telemetry, the ranked build order, and deep API detail for the top 6 firewalls |
| [`docs/service-graphs.md`](docs/service-graphs.md) | The service-graph adapters: Backstage, ServiceNow CMDB, and your own KG — and the bridge builder that joins them to the network |
| [`linkml/`](linkml/) | LinkML single source of truth, generated from the ontology (schema, JSON Schema, JSON-LD context) |
| [`docs/yang-mapping.yaml`](docs/yang-mapping.yaml) | Ontology → YANG mapping (IETF NMOP alignment) |
| [`llm-on-a-stick/`](llm-on-a-stick/) | Benchmark entry: 4 tasks for llm-on-a-stick, against the MCP server |
| [`server.json`](server.json) | MCP Registry entry for `kg-mcp` (prepared; publish needs PyPI first) |
| [`SECURITY.md`](SECURITY.md) | Vulnerability reporting, credential handling, known trade-offs |
| [`tests/`](tests/) | pytest suite — runs against the real memory backend, no database |
| [`docs/guide.md`](docs/guide.md) | Full guide: discovery sources, confidence scoring, agent playbooks |
| [`docs/comparison.md`](docs/comparison.md) | How this project relates to NetBox, Nautobot, Infrahub, Batfish, Suzieq |
| [`docs/site/`](docs/site/) | Generated ontology documentation + SPARQL playground page + interactive demo page (`demo.html`) |
| [`kg_builder/demo_app.py`](kg_builder/demo_app.py) | Demo HTTP server: MCP over Streamable HTTP at `/mcp` + thin demo API (`/api/*`) on the memory backend |
| [`Dockerfile`](Dockerfile) + [`render.yaml`](render.yaml) | Demo image (HTTP entrypoint by default, stdio via `KG_TRANSPORT=stdio`) + Render Free Blueprint for the live demo |
| [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml) | Builds the demo image and pushes it to GHCR (`:demo`, `:latest`) on push to main |
| [`CHANGELOG.md`](CHANGELOG.md) | Release notes |

## Project structure

```
agent-net-kg/
├── docker-compose.yml        # FalkorDB (default) + Neo4j + Fuseki profiles
├── pyproject.toml            # pip install -e ".[falkor|neo4j|aws|azure|llm|mcp|batfish|linkml]"
├── server.json               # MCP Registry entry for kg-mcp
├── ontology.ttl              # the ontology
├── kg_builder/               # config, store, loader, queries, discovery, MCP, verify, bridge
│   └── connectors/           # demo, campus, datacenter, netbox, suzieq,
│                             # infrahub, backstage, custom-kg, meraki,
│                             # dna_center, aws, azure, equinix, snmp_lldp,
│                             # servicenow, bgp, file
├── agent/                    # troubleshoot.py (rule-based) + llm.py (Replicate/Gemini)
├── sparql/                   # playground: 12 .rq queries + Fuseki setup
├── linkml/                   # LinkML schema + generated JSON Schema/context
├── llm-on-a-stick/           # benchmark entry: 4 tasks + service definition
├── scripts/                  # benchmark, SPARQL page + docs generators
├── tests/                    # pytest, no DB needed
└── docs/                     # guide, launch kit, logo, banner
```

## The model

```
Layer 7  Business services     checkout, payments, inventory, WMS
Layer 6  Applications          APIs, web apps, databases, DNS, CDN
Layer 5  Cloud                 AWS/Azure VPCs, Transit Gateway, cloud routers
Layer 4  Interconnection       Equinix IBX, Fabric, Direct Connect, ExpressRoute
Layer 3  Logical network       VRFs, VLANs, subnets, BGP, OSPF, SD-WAN overlays
Layer 2  WAN / carriers        MPLS, DIA internet, broadband, dual-ISP per site
Layer 1  Physical              routers, switches, firewalls, SD-WAN edges, APs
Layer 0  Agent bridge          ServiceDependency → NetworkPath → Hypothesis → Root Cause
```

Three relationships do most of the work: transitive `dependsOn` (blast
radius in one query), symmetric `connectsTo` (adjacency via LLDP/CDP and
cloud APIs), and `hasNetworkPath` — the bridge from a service dependency
to the network path carrying it.

## Who this is for

- **Agent builders** adding network awareness to troubleshooting agents
- **NetOps / SRE teams** who want agents to resolve network-layer incidents
  instead of escalating them
- **Enterprise architects** modeling service-to-network dependency

## Validation and trust

OWL describes meaning; it will not tell you a record is missing a
required property. SHACL does:

```bash
pyshacl -s shapes/agent-net-kg.shacl.ttl -d sample-instances.ttl
```

Every device needs a hostname, every link a status, every dependency
both endpoints and its network path, every hypothesis a verification
query. CI runs this on the sample data **and** on the demo connector's
exported RDF (`kg_builder/export.py` turns any connector topology into
Turtle in the ontology's terms), and a deliberately-broken fixture must
fail. A graph that passes SHACL is a graph the agent can reason about.

The ontology is versioned: `owl:versionIRI` + `owl:versionInfo` in the
header, named GitHub releases, and a [changelog](CHANGELOG.md). The
JSON-LD context (`agent-net-kg.context.jsonld`) is generated from the
ontology itself, so the Turtle and the JSON can never drift apart.

## Roadmap

- **v0.1.0:** release, SHACL validation, demo GIF, comparison page,
  Discussions + good first issues.
- **v0.2.0:** NetBox connector, MCP server, SPARQL playground,
  campus dataset, scored benchmark (11/11).
- **v0.3.0:** Batfish + graph verification of proposed fixes,
  Suzieq and Infrahub connectors, data-center dataset, YANG/NMOP
  mapping, LinkML single source of truth, SECURITY.md + hardening,
  llm-on-a-stick entry, MCP Registry entry prepared, benchmark 13/13.
- **v0.3.1:** service-graph adapters — a Backstage catalog
  connector, a ServiceNow CMDB service-graph mapping (business
  services, applications, `dependsOn`/`runsOn` from `cmdb_rel_ci`),
  and a generic custom-KG adapter (JSON graph + YAML mapping) — plus
  the bridge builder that joins a service dependency to a network
  path, and benchmark tasks scoring it (15/15). The ontology now
  covers a service-oriented KG's runtime shape: `RuntimePlatform`
  (GKE, PCF, cloud, on-prem) with `platformType`, `Log` and `Trace`
  beside `Metric`, and `hasTelemetry` from a service to its
  telemetry — so a service's "where it runs" and its metrics, logs
  and traces are in the graph an agent reasons over. And the value
  beyond troubleshooting: a change-impact query (`change_impact` —
  what breaks if this node goes down, and is there a failover?) with
  benchmark task 16 (16/16), a LibreNMS connector for the small and
  medium networks that run it, and a tier map
  ([`docs/tiers.md`](docs/tiers.md)) of which tools large, medium,
  and small companies use and which telemetry each produces. Plus a
  connector map ([`docs/connectors.md`](docs/connectors.md)): 50
  network and firewall tools with each one's read-only API and
  telemetry, a ranked build order, and deep API detail for the top 6
  firewalls.
- **v0.3.2:** the first two firewall connectors from the
  connector map's ranked build order — Palo Alto PAN-OS and Fortinet
  FortiGate (firewall, interfaces, zones, rules, IPSec tunnels) —
  plus a Gemini LLM backend for the troubleshooting agent,
  live-tested with a real key.
- **v0.3.3:** the next two firewall connectors — OPNsense and
  Cisco FMC (managed FTD firewalls, interfaces, zones, access
  policies and rules, NAT rules, static routes, BGP peers, VPN
  topologies) — with the FMC token revoked at the end of discovery
  and a new `Route` class in the ontology.
- **v0.3.4 (now):** 44 connectors — the ranked connector map built
  out (Check Point, pfSense, Zabbix, Infoblox, F5 BIG-IP, Cisco ACI,
  UniFi, Aruba Central, phpIPAM, VMware NSX, Cisco SD-WAN vManage,
  Oxidized, Juniper SRX, Sophos SFOS 23, Kentik, SonicWall,
  ThousandEyes, Cisco ISE, PRTG), three live public-data feeds
  (RIPE RIS Live, RIPE Atlas, PeeringDB/CAIDA AS Rank/IHR), and the
  public demo with its MCP endpoint.
- **Next:** publish the package on PyPI, publish the MCP Registry
  entry, contribute the llm-on-a-stick section upstream, refresh the
  demo video for v0.3.4.
- **Later:** live Docker verification of the full stack, a second
  real-world dataset from a contributor, w3id namespace migration once
  the registration PR merges.

See [`docs/comparison.md`](docs/comparison.md) for what this project is
and is not, versus the tools you already run.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — new connectors, queries, and
real-world war stories are all welcome. Good first issues are labeled
`good first issue`. Run `python -m pytest tests/ -q` before opening a PR.

## License

MIT — see [LICENSE](LICENSE). Use it, fork it, build a product on it.

---

<p align="center">
  <strong>⭐ If this saves your team one 2am page to a network SME, star the repo — it helps other agent builders find it.</strong>
</p>
