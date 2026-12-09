# Launch kit — getting stars (v0.3.0)

The repo is a working system now, not a set of documents. Stars come
from reaching the right people in the right places, in the first 48
hours. Post in this order. Nothing here is published — every post
below needs a go-ahead on the exact copy and destination first.

## What's new in v0.3.0 (the launch story)

v0.1.0 proved the ontology was valid. v0.2.0 made it a working system.
v0.3.0 makes it one an operator can trust and an agent can be graded on:

- **Verification, not just diagnosis.** The agent recommends a failover;
  `verify_failover` checks it against the graph first (target exists,
  healthy, a link, independent of the failing node) — and a Batfish
  path proves a proposed config change will not break reachability in
  the model. The MCP server exposes verification as a tool.
- **Three datasets, one scored benchmark.** Enterprise WAN, campus, and
  a spine-leaf data center — 13 retrieval tasks, 13/13 exact, run in CI.
- **More ways in.** Suzieq (observed state, timestamped) and Infrahub
  (graph-native source of truth) join NetBox, Meraki, DNA Center, AWS,
  Azure, Equinix, SNMP LLDP, ServiceNow and BGP file.
- **A benchmark entry.** Four tasks for llm-on-a-stick (the MCP-first
  network-engineering benchmark) that grade a model on using `kg-mcp`,
  with canary values so memorised answers cannot pass.
- **Maturity you can check.** LinkML single source of truth, YANG/NMOP
  mapping, SHACL CI gate, `SECURITY.md`, pip-audit in CI, TLS on by
  default, localhost-bound compose.
- **MCP Registry entry prepared** (`server.json`), pending the PyPI
  publish — see `docs/mcp-registry.md`.

The one-line story is unchanged: *the agent stops at the network layer
and pages a human; this gives it the network layer so it keeps going.*
v0.3.0 adds the second line: *and it verifies its fix before trusting it.*

## 1. Hacker News — Show HN (post Tuesday–Thursday, ~9am ET)

**Title:** Show HN: agent-net-kg – give troubleshooting agents the network layer

**Body:**
> Troubleshooting agents are good — when they have context. Give one a
> service-dependency graph and it will chase a failing service through its
> dependencies and often find the root cause.
>
> But that graph stops at the service boundary. The moment the fault is in
> the network — a flapping BGP peer, a saturated Direct Connect, a firewall
> rule — the agent has nothing to traverse. It stops, and a human network
> expert gets paged.
>
> I built an open OWL ontology that adds the network layer to the same
> knowledge graph: sites, devices, links, cloud interconnects, BGP,
> firewall rules — plus a bridge (ServiceDependency → NetworkPath →
> Hypothesis → Root Cause) so the agent can keep going and store what it
> learned for the next incident.
>
> v0.3.0 is a working system, not a spec: an ingestion pipeline from
> NetBox, Suzieq, Infrahub, Meraki, DNA Center and the clouds into
> FalkorDB/Neo4j (or a zero-dependency in-memory demo), an MCP server
> with 7 tools, a SPARQL playground, three datasets and a 13/13 scored
> benchmark. New in this release: the agent verifies its own failover
> recommendation against the graph before trusting it, and a Batfish
> path checks a proposed config change will not break reachability.
>
> The 2-minute demo still works: a flapping Direct Connect takes down
> checkout, the agent finds it and fails over to ExpressRoute — verified.
> Repo: <link>
>
> Docs: <docs link> · Demo video (91s): <video link>

Reply to every comment in the first hours. The best HN threads are the
maintainer answering questions. Never ask for upvotes.

## 2. Reddit

- **r/networking** — "I modeled enterprise network topology as a knowledge
  graph so troubleshooting agents stop going blind at the network layer"
  (lead with the verification angle: the agent checks its own fix)
- **r/knowledgegraph** and **r/semanticweb** — ontology + agent-bridge
  design, LinkML single source of truth, YANG/NMOP mapping
- **r/sysadmin** — the "what changed?" angle; on-call war stories land here
- **r/devops / r/sre** — blast-radius and incident-response angle; the
  13/13 benchmark as the "does it actually work?" answer

Post the story of one incident, not the repo. Link at the end. Rewrite
per subreddit; do not cross-post the same text.

## 3. X / Threads / LinkedIn (same day as HN)

> Your troubleshooting agent found the failing service. Then it hit the
> network layer, had nothing to traverse, and paged a human.
>
> I open-sourced an ontology that adds the network to the same knowledge
> graph agents already use — so the agent can go from service → dependency
> → network path → flapping BGP peer → root cause, and remember it for
> next time.
>
> v0.3.0: it now verifies its own failover before trusting it, and a
> Batfish check proves a config change won't break reachability.
>
> <link>

LinkedIn version: same hook, plus a paragraph on why service graphs stop at
the boundary, a paragraph on verification (agents that check their own
fixes are the ones operators will trust), and a call for agent builders
and NetOps feedback.

## 4. Keep the momentum (week 1–2)

- **Answer issues fast.** First-week responsiveness decides whether
  contributors stay.
- **Add the issues people ask for** — label easy ones `good first issue`.
  Four are open (#2–#5); the v0.3.0 work did not close them.
- **One follow-up post** with the most interesting thing someone found
  using it (a real SPOF, a wrong firewall rule, an agent resolving an
  incident end to end).
- **Talk to the graph vendors** — Neo4j, GraphDB, Stardog communities and
  Discords; they amplify good ontologies.
- **Publish the MCP Registry entry** once the package is on PyPI
  (see `docs/mcp-registry.md`) — directories ingest the registry, so
  one publish propagates.
- **Contribute the llm-on-a-stick section upstream** (see
  `llm-on-a-stick/README.md`) — the benchmark's own audience is the
  exact audience for this project.

## What makes projects like this get stars

1. **A 2-minute "aha"** — the sample incident does this: run the bridge
   query, see the flapping Direct Connect behind the checkout latency.
   Protect that demo.
2. **A clear enemy** — "the agent stops and pages a human" vs "the agent
   keeps going and finds it".
3. **Verification over claims** — an agent that checks its own fix is a
   story operators believe; a benchmark score (13/13) is a number they
   can check.
4. **Real usefulness over completeness** — queries an agent runs at 2am beat
   exhaustive class lists.
5. **Fast maintainer replies** in week one.
6. **A name people can remember** — `agent-net-kg`.
