# Launch kit — getting stars (demo live; drafts version-agnostic)

The repo is a working system with a live demo now, not a set of
documents. Stars come from reaching the right people in the right
places, in the first 48 hours. Post in this order. **Nothing here is
published** — every post below needs a go-ahead on the exact copy and
destination first. Drafts live in `docs/launch/` (all marked DRAFT);
this kit is the plan, not the copy.

## Where things stand (checked 2026-12-11)

- **v0.3.4 released** — tag + GitHub release with 7 assets, docs site
  live at 0.3.4, CI green. The launch drafts describe the released
  product (44 connectors) and name no version, so they stay accurate
  as `main` moves.
- **Live demo** — the product runs on Render Free, no install needed:
  - Interactive demo: <https://sangeeth-talluri.github.io/agent-net-kg/demo.html>
    (troubleshoot form, graph explorer, blast-radius lookup)
  - API + MCP: <https://agent-net-kg-demo.onrender.com> — `GET /`,
    `GET /api/health`, `POST /api/troubleshoot`,
    `GET /api/blast-radius`, `GET /api/graph`, `POST /mcp`
    (MCP over Streamable HTTP, stateless). Docker image is public:
    `docker pull ghcr.io/sangeeth-talluri/agent-net-kg:latest`.
  - Free-tier caveat, stated on the demo page: Render sleeps after
    15 minutes idle, ~1 minute to wake.
- **44 connectors** — firewalls PAN-OS, FortiGate, OPNsense, Cisco
  FMC/FTD, Check Point, pfSense, Juniper SRX, Sophos, SonicWall;
  Zabbix, PRTG, Infoblox, phpIPAM, F5 BIG-IP, Cisco ACI, VMware NSX,
  UniFi, Aruba Central, Cisco SD-WAN vManage, Oxidized, Kentik,
  ThousandEyes, Cisco ISE; service
  graphs (Backstage, ServiceNow CMDB, custom KG); NetBox, Suzieq,
  Infrahub, LibreNMS, Meraki, DNA Center, AWS, Azure, Equinix, SNMP
  LLDP, ServiceNow, BGP file; and
  three **live-data** connectors with real live tests (see below).
- **Live data, not just fixtures** — RIPE RIS Live (real-time BGP
  stream, no key), RIPE Atlas (live traceroute/ping), and an
  internet-intel bundle (PeeringDB + CAIDA AS Rank + IHR), all verified
  against the public feeds from this machine. The `bgp_flaps` tool and
  `NetworkPath` verification now have live data behind them.
- **Numbers** — 306 pytest tests (4 skipped), benchmark 16/16 exact,
  ruff clean, ontology 694 triples / 91 classes / 49 object properties / 35
  datatype properties, 8 MCP tools, 3 sample datasets (enterprise WAN,
  campus, spine-leaf data center).
- **Attention surface** — 1 star, 0 forks (2026-12-10). Discussions
  enabled. Good-first-issues #2–#5 open, zero comments on all four.
  w3id PR <https://github.com/perma-id/w3id.org/pull/7473> still OPEN
  (namespace still `example.org` until it merges — do not claim the
  w3id namespace works).
- **Not yet published** — launch posts (drafts in `docs/launch/`),
  PyPI package, MCP Registry entry, llm-on-a-stick upstream PR. Each
  needs its own explicit go-ahead; see "What still needs a go-ahead"
  at the bottom.

## What's new since v0.3.0 (the launch story)

v0.3.0 made it a system an operator can trust and an agent can be
graded on. v0.3.4 adds the two things the launch research said were
missing most:

- **A live demo, no install.** The research's #1 gap was "no hosted
  playground". Now anyone can open the demo page, type "checkout
  latency", and watch the agent trace it to a degraded Direct Connect
  and a flapping BGP peer — in under a minute, no Docker, no pip.
- **Live data behind the agent.** Three connectors read real-time
  public feeds (RIPE RIS Live BGP, RIPE Atlas measurements,
  PeeringDB/AS Rank/IHR enrichment), each live-tested, so the
  troubleshooting story is no longer fixture-only.
- **Nine firewall connectors** (PAN-OS, FortiGate, OPNsense, FMC,
  Check Point, pfSense, Juniper SRX, Sophos, SonicWall) and the rest
  of the ranked 50-tool connector map built out to rank 24, plus
  change-impact analysis (blast radius of a planned change) and the
  service-graph bridge (Backstage / ServiceNow / custom KG).

The one-line story is unchanged: *the agent stops at the network layer
and pages a human; this gives it the network layer so it keeps going.*
v0.3.4 adds the second line: *and you can try it in the browser right
now, against live BGP data.*

## Honest limits (state these in the posts, don't hide them)

- No live vendor system was available to test against. The vendor
  connectors were tested with fake transports; field shapes
  come from vendor docs or secondary sources, and FMC reports config,
  not live state. The live-tested parts are the RIS Live / Atlas /
  internet-intel connectors and the demo itself.
- The demo runs the rule-based agent on the memory backend with sample
  datasets — no LLM key, no real customer network.
- The ontology namespace is still `example.org` (w3id PR open).
- The demo sleeps after 15 idle minutes on Render Free.

## 1. Hacker News — Show HN (post Tuesday–Thursday, ~9am ET)

Draft: `docs/launch/hacker-news-show-hn.md`.

Title: **Show HN: agent-net-kg – give troubleshooting agents the
network layer**

Lead with the demo link, then the problem in one paragraph, then what
it does, then the honest limits. Reply to every comment in the first
hours. The best HN threads are the maintainer answering questions.
Never ask for upvotes. Timing note from the research: December is a
holiday lull and January (Tue 9 AM ET) is the stronger window — B
decides the date; the drafts are ready either way.

## 2. Reddit

Draft: `docs/launch/reddit-r-networking.md` (r/networking first).

- **r/networking** — the BGP-flap war story; lead with the live demo,
  link at the end.
- **r/knowledgegraph** and **r/semanticweb** — ontology + agent-bridge
  design, LinkML single source of truth, YANG/NMOP mapping.
- **r/sysadmin** — the "what changed?" angle; on-call war stories land
  here.
- **r/devops / r/sre** — blast-radius and incident-response angle; the
  16/16 benchmark as the "does it actually work?" answer.

Post the story of one incident, not the repo. Rewrite per subreddit;
do not cross-post the same text. No marketing speak.

## 3. X / Threads / LinkedIn (same day as HN)

Drafts: `docs/launch/x-thread.md`, `docs/launch/linkedin.md`.

Same hook everywhere: your troubleshooting agent found the failing
service, hit the network layer, had nothing to traverse, and paged a
human. Now it can keep going — and you can try it live. Demo link
first, repo link last.

## 4. Keep the momentum (week 1–2)

- **Answer issues fast.** First-week responsiveness decides whether
  contributors stay. Good-first-issues #2–#5 are open with zero
  comments — answer the first person who picks one up within a day.
- **Add the issues people ask for** — label easy ones `good first
  issue`.
- **One follow-up post** with the most interesting thing someone found
  using it (a real SPOF, a wrong firewall rule, an agent resolving an
  incident end to end).
- **Talk to the graph vendors** — Neo4j, GraphDB, Stardog communities
  and Discords; they amplify good ontologies.
- **Publish the MCP Registry entry** once the package is on PyPI
  (see `docs/mcp-registry.md`) — directories ingest the registry, so
  one publish propagates.
- **Contribute the llm-on-a-stick section upstream** (see
  `llm-on-a-stick/README.md`) — the benchmark's own audience is the
  exact audience for this project.

## What makes projects like this get stars

1. **A 2-minute "aha"** — the live demo does this: type a symptom,
   see the flapping Direct Connect behind the checkout latency.
   Protect that demo.
2. **A clear enemy** — "the agent stops and pages a human" vs "the
   agent keeps going and finds it".
3. **Verification over claims** — an agent that checks its own fix is
   a story operators believe; a benchmark score (16/16) is a number
   they can check.
4. **Real usefulness over completeness** — queries an agent runs at 2am
   beat exhaustive class lists.
5. **Fast maintainer replies** in week one.
6. **A name people can remember** — `agent-net-kg`.

## What still needs a go-ahead (nothing here is approved yet)

- **Launch posts** — the four drafts in `docs/launch/` need approval
  of exact copy and destination before any of them is posted.
- **PyPI publish** — package builds cleanly (0.3.4 sdist + wheel,
  `twine check` passed 2026-12-10) and the version matches
  `server.json`. The publish workflow
  (`.github/workflows/publish-pypi.yml`, Trusted Publishing/OIDC,
  no stored token) is ready and runs only when a GitHub release is
  published, after checking the release tag matches the package
  version. Still needs B: a PyPI account, the one-time pending
  publisher (project `agent-net-kg`, owner `Sangeeth-Talluri`,
  repository `agent-net-kg`, workflow `publish-pypi.yml`,
  environment `pypi`), and the explicit go-ahead — which is the
  release itself. `server.json` is bumped to 0.3.4 to match; if the
  trusted publisher is set up after this release, the first PyPI
  publish rides the next version bump + release.
- **MCP Registry entry** — `server.json` is valid against the official
  schema (checked 2026-12-10, name
  `io.github.Sangeeth-Talluri/agent-net-kg`, version 0.3.4) and the
  publish workflow (`.github/workflows/publish-registry.yml`, manual
  only, OIDC) is ready, but it cannot run before the PyPI package
  exists — and each published registry version is immutable.
- **llm-on-a-stick upstream PR** — the entry is prepared, not opened.
- **w3id namespace** — PR #7473 is open; do not claim
  `w3id.org/agent-net-kg` resolves until it merges.
