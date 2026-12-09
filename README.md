# Network Topology Ontology for Agent-Driven Troubleshooting

> **AI agents can troubleshoot your services — until the fault is in the
> network. Then they stop, and someone pages a network SME. This project
> fixes that.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Ontology: OWL/RDF](https://img.shields.io/badge/ontology-OWL%2FRDF-green.svg)](ontology.ttl)
[![Validated](https://img.shields.io/badge/TTL-validated-brightgreen.svg)](.github/workflows/validate.yml)

---

## The idea

Troubleshooting agents are good — *when they have context*. Give an agent a
service-dependency graph and it will chase a failing service through its
dependencies, check health and latency, and often find the root cause.

But the service graph stops at the service boundary. The moment the real
fault is one layer down — a flapping BGP peer, a saturated Direct Connect, a
firewall rule, an MTU mismatch — the agent has nothing to traverse. It
stops, and a human network expert gets paged.

**This project puts the network layer into the same knowledge graph the
agents already use.** Same graph, one more layer — so the agent that found
"checkout is slow because payment is slow" can keep going: *payment is slow
because the path to it crosses a degraded Direct Connect whose BGP session
is flapping after yesterday's maintenance.* No SME required.

## How an agent uses it

```
symptom: checkout latency
  → service: checkout-api
  → dependency: checkout-api calls payment-api
  → network path: the dependency is carried by path-checkout-payment
  → hops: firewall → SD-WAN → ISP → Equinix → Direct Connect → cloud router
  → hop health: Direct Connect degraded, BGP peer flapping
  → what changed: maintenance on that Direct Connect yesterday
  → hypothesis: BGP flap on Direct Connect (evidence: alert + flap count)
  → verify: run the hypothesis's SPARQL query
  → remediate: fail over to ExpressRoute
```

Every step is a graph traversal. The session — hypotheses, evidence, root
cause, fix — is stored back in the graph, so the next agent facing the same
symptom starts from the last answer instead of from zero.

## What this is

An **industry-agnostic ontology** (OWL/RDF Turtle) for the network layer,
plus a working example and ready-made queries. A large retailer was the
original example — stores at the edge, distribution centers, Equinix,
cloud — but the ontology itself is generic: branches, campuses, data
centers, colo, and cloud, in any industry.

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

Three relationships do most of the work:

| Relationship | Why it matters |
|---|---|
| `dependsOn` (transitive) | Blast radius in one query |
| `connectsTo` (symmetric) | Physical/logical adjacency, via LLDP/CDP and cloud APIs |
| `traverses` / `hasNetworkPath` | The bridge: which network path carries a service dependency |

## Try it in 2 minutes

```sparql
# The bridge query — the one an agent runs instead of paging a network SME.
# Which network path carries checkout→payment, and what is on it?
PREFIX net: <https://example.org/ontology/network#>
PREFIX ex:  <https://example.org/instances/>
SELECT ?path ?element ?status WHERE {
  ex:dep-checkout-payment net:hasNetworkPath ?path .
  ?path net:consistsOf ?element .
  OPTIONAL { ?element net:status ?status }
}
# -> firewall, SD-WAN edge, ISP circuit, Equinix router,
#    Direct Connect (degraded), cloud router
```

More queries in [`troubleshooting-queries.md`](troubleshooting-queries.md):
blast radius, path trace, single points of failure, *"what changed?"*,
firewall block check, BGP flaps, carrier outage, MTU mismatch, stale data,
and the agent-session query.

## What's inside

| File | What it is |
|---|---|
| [`ontology.ttl`](ontology.ttl) | The ontology — classes, relationships, properties, agent bridge layer |
| [`sample-instances.ttl`](sample-instances.ttl) | A generic enterprise modeled end-to-end, with a live incident and the agent session that solved it |
| [`troubleshooting-queries.md`](troubleshooting-queries.md) | 10 SPARQL queries (+ Cypher for the big two) |
| [`docs/guide.md`](docs/guide.md) | Full guide: discovery sources, confidence scoring, agent playbooks |
| [`docs/launch-kit.md`](docs/launch-kit.md) | Launch posts for HN, Reddit, X, LinkedIn |

## Auto-discovery, not hand-drawn diagrams

Every class maps to a source system — LLDP/CDP, DNA Center / Meraki /
CloudVision, SD-WAN orchestrators, AWS/Azure/GCP APIs, Equinix Fabric,
BGP feeds, IPAM, CMDB, NetFlow. Every fact carries a confidence score, a
discovery source, and a `lastSeen` timestamp, so the graph — and the agent
reasoning over it — knows what it trusts and what is stale. Full mapping in
[`docs/guide.md`](docs/guide.md).

## Who this is for

- **Agent builders** adding network awareness to troubleshooting agents
- **NetOps / SRE teams** who want agents to resolve network-layer incidents
  instead of escalating them
- **Enterprise architects** modeling service-to-network dependency

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — new device types, discovery
mappings, queries, and real-world war stories are all welcome. Good first
issues are labeled `good first issue`.

## License

MIT — see [LICENSE](LICENSE). Use it, fork it, build a product on it.

---

⭐ **If this saves your team one 2am page to a network SME, star the repo —
it helps other agent builders find it.**
