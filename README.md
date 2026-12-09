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
  <img src="https://img.shields.io/badge/ontology-OWL%2FRDF-green.svg" alt="Ontology: OWL/RDF">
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
symptom starts from the last answer instead of from zero.

## Try it in 2 minutes

```sparql
# The bridge query — the one an agent runs instead of paging a network SME.
# Which network path carries checkout → payment, and what is on it?
PREFIX net: <https://retail.example/ontology/network#>
PREFIX ex:  <https://retail.example/instances/>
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
| [`ontology.ttl`](ontology.ttl) | The ontology — 8 layers, agent bridge included (523 triples) |
| [`sample-instances.ttl`](sample-instances.ttl) | A generic enterprise modeled end-to-end, with a live incident and the agent session that solved it |
| [`troubleshooting-queries.md`](troubleshooting-queries.md) | 10 SPARQL queries (+ Cypher for the big two) |
| [`docs/guide.md`](docs/guide.md) | Full guide: discovery sources, confidence scoring, agent playbooks |
| [`docs/launch-kit.md`](docs/launch-kit.md) | Launch posts for HN, Reddit, X, LinkedIn |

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

Three relationships do most of the work:

| Relationship | Why it matters |
|---|---|
| `dependsOn` (transitive) | Blast radius in one query |
| `connectsTo` (symmetric) | Physical/logical adjacency, via LLDP/CDP and cloud APIs |
| `hasNetworkPath` | The bridge: which network path carries a service dependency |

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

<p align="center">
  <strong>⭐ If this saves your team one 2am page to a network SME, star the repo — it helps other agent builders find it.</strong>
</p>
