# Launch kit — getting stars

The repo is packaged. Stars come from reaching the right people in the
right places, in the first 48 hours. Post in this order.

## 1. Hacker News — Show HN (post Tuesday–Thursday, ~9am ET)

**Title:** Show HN: Give your troubleshooting agents the network layer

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
> It ships with a generic enterprise and a live incident you can
> troubleshoot in 2 minutes: a flapping Direct Connect takes down checkout.
> Repo: <link>

Reply to every comment in the first hours. The best HN threads are the
maintainer answering questions.

## 2. Reddit

- **r/networking** — "I modeled enterprise network topology as a knowledge
  graph so troubleshooting agents stop going blind at the network layer"
- **r/knowledgegraph** and **r/semanticweb** — ontology + agent-bridge design
- **r/sysadmin** — the "what changed?" angle; on-call war stories land here
- **r/devops / r/sre** — blast-radius and incident-response angle

Post the story of one incident, not the repo. Link at the end.

## 3. X / Threads / LinkedIn (same day as HN)

> Your troubleshooting agent found the failing service. Then it hit the
> network layer, had nothing to traverse, and paged a human.
>
> I open-sourced an ontology that adds the network to the same knowledge
> graph agents already use — so the agent can go from service → dependency
> → network path → flapping BGP peer → root cause, and remember it for
> next time.
>
> <link>

LinkedIn version: same hook, plus a paragraph on why service graphs stop at
the boundary, and a call for agent builders and NetOps feedback.

## 4. Keep the momentum (week 1–2)

- **Answer issues fast.** First-week responsiveness decides whether
  contributors stay.
- **Add the issues people ask for** — label easy ones `good first issue`.
- **One follow-up post** with the most interesting thing someone found
  using it (a real SPOF, a wrong firewall rule, an agent resolving an
  incident end to end).
- **Talk to the graph vendors** — Neo4j, GraphDB, Stardog communities and
  Discords; they amplify good ontologies.
- **A 5-minute demo video** (screen record the bridge query on the sample
  data) doubles conversion from visitors to stars.

## What makes projects like this get stars

1. **A 2-minute "aha"** — the sample incident does this: run the bridge
   query, see the flapping Direct Connect behind the checkout latency.
   Protect that demo.
2. **A clear enemy** — "the agent stops and pages a human" vs "the agent
   keeps going and finds it".
3. **Real usefulness over completeness** — queries an agent runs at 2am beat
   exhaustive class lists.
4. **Fast maintainer replies** in week one.
5. **A name people can remember** — consider a short project name
   (e.g. `agent-net-kg`, `netlayer-kg`) instead of a long descriptive repo
   name, before the launch post goes out.
