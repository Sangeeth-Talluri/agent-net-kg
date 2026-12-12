# DRAFT — DO NOT POST without B's explicit go-ahead on the exact copy and destination

# Hacker News — Show HN

**Post Tuesday–Thursday, ~9am ET. Title:**

Show HN: agent-net-kg – give troubleshooting agents the network layer

**Body:**

Try it live, no install: https://sangeeth-talluri.github.io/agent-net-kg/demo.html — type "checkout latency" and watch the agent trace it to a degraded Direct Connect and a flapping BGP peer.

Troubleshooting agents are good — when they have context. Give one a service-dependency graph and it will chase a failing service through its dependencies and often find the root cause.

But that graph stops at the service boundary. The moment the fault is in the network — a flapping BGP peer, a saturated Direct Connect, a firewall rule — the agent has nothing to traverse. It stops, and a human network expert gets paged.

I built an open OWL ontology that adds the network layer to the same knowledge graph: sites, devices, links, cloud interconnects, BGP, firewall rules — plus a bridge (ServiceDependency → NetworkPath → Hypothesis → Root Cause) so the agent can keep going and store what it learned for the next incident.

What it is now: a working system, not a spec. An ingestion pipeline from 44 sources — NetBox, Suzieq, Infrahub, Meraki, DNA Center, the clouds, nine firewalls (PAN-OS, FortiGate, OPNsense, Cisco FMC, Check Point, pfSense, Juniper SRX, Sophos, SonicWall), Zabbix, PRTG, Infoblox, phpIPAM, F5 BIG-IP, Cisco ACI, VMware NSX, UniFi, Aruba Central, Cisco SD-WAN, Oxidized, Kentik, ThousandEyes, Cisco ISE, and three live public feeds (RIPE RIS Live BGP, RIPE Atlas measurements, PeeringDB/AS Rank/IHR) — into FalkorDB/Neo4j or a zero-dependency in-memory demo. An MCP server with 8 tools, a SPARQL playground, three datasets, a 16/16 scored benchmark, change-impact analysis (blast radius of a planned change), and a verifier that checks a proposed failover against the graph before trusting it.

The live demo runs on Render Free with the rule-based agent and sample data, and the MCP server is there too (Streamable HTTP at https://agent-net-kg-demo.onrender.com/mcp). Docker image: `docker pull ghcr.io/sangeeth-talluri/agent-net-kg:latest`.

Honest limits: no live vendor firewall was available to test against, so the firewall connectors were tested with fake transports and their field shapes come from vendor docs — the live-tested parts are the RIPE/PeeringDB feeds and the demo itself. The demo is sample data, not a real network. The ontology namespace is still example.org (w3id PR open).

Repo: https://github.com/Sangeeth-Talluri/agent-net-kg
Docs: https://sangeeth-talluri.github.io/agent-net-kg/

---

**Suggested first comment (post this yourself right after submitting):**

I'm the author. Happy to answer anything — especially the hard questions: how this differs from NetBox/Batfish/Infrahub (it's a layer on top of them, not a replacement — there's a comparison in docs/comparison.md), what the agent gets wrong, and what a real deployment would need. What I'd most like to hear: if you run a network and an agent, what would you point this at first?
