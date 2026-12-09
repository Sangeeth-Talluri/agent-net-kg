# How agent-net-kg relates to the network tools you already run

agent-net-kg is not a source of truth, not a config verifier, and not an
observability platform. It is the **agent-consumable layer on top of the
systems that already are those things**: it joins intended state from
your source of truth with actual state from live connectors, and hands
troubleshooting agents one graph they can query.

Star counts below are point-in-time (checked 2026-12-09); the
relationships matter more than the numbers.

| Tool | What it is | Relationship to agent-net-kg |
|---|---|---|
| [NetBox](https://github.com/netbox-community/netbox) (~22k stars) | Intended-state source of truth for IPAM and DCIM. Does not touch devices directly. | **#1 discovery source.** Read-only import of sites, devices, circuits, and prefixes, with provenance. The graph flags drift between NetBox's intended state and what live connectors see. |
| [Nautobot](https://github.com/nautobot/nautobot) (~1.7k stars) | NetBox fork grown into a network automation platform: Jobs, Git workflows, validation, and an MCP server. | A discovery source and an automation peer. Where Nautobot runs jobs, agent-net-kg answers "what is affected?" and "what changed?" before the job runs. |
| [Infrahub](https://github.com/opsmill/infrahub) (~560 stars) | Graph-native source of truth on Neo4j: schema-first YAML, Git-like data branching, federation, MCP, and explicit "AIOps knowledge graph" positioning. | The closest architectural cousin — and the reason this project stays a **layer, not a platform**. Infrahub is where network data is authored; agent-net-kg is where it is joined to the service graph for troubleshooting. A schema/export mapping is planned, not a rebuild. |
| [Batfish](https://github.com/batfish/batfish) (~1.6k stars) | Pre-change config verification using symbolic analysis: what a config change *will* do before you apply it. | **Verifier for proposed fixes.** When the agent recommends "fail over to ExpressRoute" or "roll back the change", Batfish checks the recommendation before anyone acts on it. Not a clone target — proof is Batfish's job. |
| [Suzieq](https://github.com/netenglabs/suzieq) (~900 stars) | Multi-vendor observability with timestamped, normalized data: interface state, routes, BGP, LLDP, over time. | **Telemetry and evidence source.** Suzieq's time-series answers "when did this start degrading?" — the evidence a hypothesis needs before it becomes a root cause. |
| Forward Networks / Kentik | Commercial digital-twin / network-intelligence platforms (Forward has MCP tools; Kentik is SaaS with Labs tools open source). | Not integrated. They are what enterprises buy when they want a managed twin; agent-net-kg is the open layer for teams that already run the open tools above. |

## What this project is not

- **Not a replacement source of truth.** If you have NetBox or Infrahub,
  keep them. This project reads them; it does not re-author them.
- **Not a config verifier.** It will not prove a change is safe. Batfish
  does that, and the agent should call it before recommending a change.
- **Not a monitoring system.** It holds the current graph and the recent
  evidence; Suzieq and your existing monitoring hold the time series.
- **Not a platform.** The moment this project grows a source-of-truth UI,
  a time-series store, or its own config verifier, it is competing with
  mature tools instead of connecting them. That is the failure mode.

## The differentiation in one line

NetBox knows what the network *should* look like. Suzieq knows what it
*does* look like. Batfish knows what a change *would* do. agent-net-kg
is the layer that puts all three answers next to the service graph, so a
troubleshooting agent can ask "checkout is slow — is it the network?"
and get an answer with evidence, instead of paging a network SME.
