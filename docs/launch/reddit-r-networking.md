# DRAFT — DO NOT POST without B's explicit go-ahead on the exact copy and destination

# Reddit — r/networking

**Title:** I modeled enterprise network topology as a knowledge graph so troubleshooting agents stop going blind at the network layer

**Body:**

Live demo, no install: https://sangeeth-talluri.github.io/agent-net-kg/demo.html — type "checkout latency" and it traces the fault to a degraded Direct Connect and a flapping BGP peer.

The problem, in one line: an AI troubleshooting agent can chase a failing service through its dependencies, but the moment the fault is in the network it has nothing to traverse — so it stops and pages a human.

I work on the agent side of this, and I got tired of watching agents die at the service boundary. So I built an open ontology that puts the network layer into the same knowledge graph the agents already use: devices, links, interconnects, BGP peers, firewall rules, plus a bridge from a service dependency to the network path underneath it. The agent can then go service → dependency → network path → flapping BGP peer → root cause, and it stores the hypothesis for the next incident.

It's a working system, not a paper: 44 connectors (NetBox, Suzieq, Infrahub, Meraki, DNA Center, AWS/Azure, nine firewalls, Zabbix, PRTG, Infoblox, phpIPAM, F5 BIG-IP, Cisco ACI, VMware NSX, UniFi, Aruba Central, Cisco SD-WAN, Oxidized, Kentik, ThousandEyes, Cisco ISE, and three live public feeds — RIPE RIS Live BGP, RIPE Atlas, PeeringDB/AS Rank/IHR), an MCP server with 8 tools, a scored benchmark (16/16), change-impact analysis, and a verifier that checks a proposed failover against the graph before the agent trusts it. It loads into FalkorDB/Neo4j or runs in-memory.

Two things I want to be straight about: no live vendor firewall was available to test against, so the firewall connectors are fake-transport tested and their field shapes come from vendor docs — the parts that are live-tested are the RIPE/PeeringDB feeds and the demo. And the demo is sample data on a free Render instance, so it sleeps after 15 idle minutes and takes about a minute to wake up.

If you run a network: what would you point this at first — and what would it get wrong? Genuinely want the criticism.

Repo: https://github.com/Sangeeth-Talluri/agent-net-kg
