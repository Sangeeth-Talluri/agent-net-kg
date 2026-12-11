# DRAFT — DO NOT POST without B's explicit go-ahead on the exact copy and destination

# X / Twitter thread (7 posts, each under 280 characters)

**1/**
Your troubleshooting agent found the failing service. Then it hit the network layer, had nothing to traverse, and paged a human.

Try the fix live, no install: https://sangeeth-talluri.github.io/agent-net-kg/demo.html

**2/**
The agent is good when it has context. Give it a service-dependency graph and it chases the fault through dependencies and finds the root cause.

But that graph stops at the service boundary.

**3/**
The fault is usually in the network: a flapping BGP peer, a saturated Direct Connect, a firewall rule.

The agent has nothing to traverse there. So it stops. A network expert gets paged at 2am.

**4/**
I open-sourced an ontology that adds the network to the same knowledge graph agents already use — devices, links, BGP, firewall rules — plus a bridge from service dependency to network path.

So the agent keeps going: service → dependency → path → flapping peer → root cause.

**5/**
v0.3.3 is a working system: 29 connectors, an MCP server with 8 tools, a 16/16 scored benchmark, change-impact analysis, and a verifier that checks a proposed failover before the agent trusts it.

**6/**
It also reads live public feeds now — RIPE RIS Live BGP, RIPE Atlas measurements, PeeringDB/AS Rank/IHR — so the agent's BGP reasoning runs on real data, not fixtures.

Honest limit: the firewall connectors are fake-transport tested; no live vendor device was available.

**7/**
The demo runs on Render Free with sample data and the rule-based agent. Type "checkout latency" and watch it find the degraded link.

Repo: https://github.com/Sangeeth-Talluri/agent-net-kg
