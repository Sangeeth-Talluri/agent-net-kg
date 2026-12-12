# DRAFT — DO NOT POST without B's explicit go-ahead on the exact copy and destination

# LinkedIn post

Your troubleshooting agent found the failing service. Then it hit the network layer, had nothing to traverse, and paged a human.

You can try the fix live, no install: https://sangeeth-talluri.github.io/agent-net-kg/demo.html — type "checkout latency" and watch the agent trace it to a degraded Direct Connect and a flapping BGP peer.

AI troubleshooting agents work well when they have context. Give one a service-dependency graph and it will chase a failing service through its dependencies and usually find the root cause. But that graph stops at the service boundary. The moment the fault is in the network — a flapping BGP peer, a saturated interconnect, a firewall rule — the agent has nothing to traverse. It stops, and a network expert gets paged. In most teams I know, that is where the automation ends and the 2am call begins.

I open-sourced agent-net-kg to close that gap: an ontology that adds the network layer to the same knowledge graph agents already use for services and dependencies. Devices, links, cloud interconnects, BGP, firewall rules — plus a bridge from a service dependency to the network path underneath it, so the agent can go from service to dependency to network path to root cause, and remember what it learned for the next incident.

It is a working system, not a spec: 44 connectors (NetBox, Suzieq, Infrahub, Meraki, DNA Center, the clouds, nine firewalls, Zabbix, PRTG, Infoblox, phpIPAM, F5 BIG-IP, Cisco ACI, VMware NSX, UniFi, Aruba Central, Cisco SD-WAN, Oxidized, Kentik, ThousandEyes, Cisco ISE, and three live public feeds — RIPE RIS Live BGP, RIPE Atlas, PeeringDB/AS Rank/IHR), an MCP server with 8 tools, a 16/16 scored benchmark, change-impact analysis for planned changes, and a verifier that checks a proposed failover against the graph before the agent trusts it. It loads into FalkorDB or Neo4j, or runs in-memory for the demo.

Two honest limits: no live vendor firewall was available to test against, so the firewall connectors are fake-transport tested with field shapes from vendor docs — the live-tested parts are the RIPE/PeeringDB feeds and the demo itself. And the demo runs sample data on a free Render instance, so it sleeps after 15 idle minutes.

If you run a network or build agents: what would you point this at first, and what would it get wrong? I want the criticism more than the praise.

Repo: https://github.com/Sangeeth-Talluri/agent-net-kg
