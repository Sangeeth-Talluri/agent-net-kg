# Security policy

## Reporting a vulnerability

Email the maintainer (see `README.md`) with a description, the
affected version, and steps to reproduce. Do not open a public issue
for a vulnerability. We aim to acknowledge within 48 hours and to ship
a fix or a mitigation within 14 days, and we will credit you in the
release notes unless you ask not to be named.

## What this project does with credentials

- **All credentials come from the environment.** Connectors read API
  keys, tokens, and passwords from environment variables
  (`NETBOX_TOKEN`, `MERAKI_API_KEY`, `DNAC_PASSWORD`,
  `SERVICENOW_PASSWORD`, `EQUINIX_CLIENT_SECRET`, `SUZIEQ_API_KEY`,
  `INFRAHUB_API_TOKEN`, `REPLICATE_API_TOKEN`, …). No credential is
  ever written to a file, a log, or the graph.
- **Connectors are read-only by default.** The NetBox, Meraki, DNA
  Center, AWS, Azure, Equinix, SNMP-LLDP, ServiceNow, Suzieq, and
  Infrahub connectors only GET data. Nothing in this project writes
  to your network or your source of truth. The Batfish verifier
  snapshots configs you point it at; it never applies a change.
- **The demo data is fake.** The built-in datasets (Acme, campus,
  data center) and the `demo` connector contain fictional topology.
  The `.env` files in the test fixtures contain fake keys.
- **The MCP server speaks stdio.** `kg-mcp` runs over standard input
  and output with no network port, so it is only reachable by the
  process that started it. It executes the same read-only queries as
  the CLI, against the graph you configured.
- **The graph stores topology, not secrets.** Node properties are
  hostnames, statuses, circuit ids, and provenance. If a connector
  ever returned a credential in a field, the loader would store it —
  so do not point a connector at an endpoint that returns secrets,
  and report it if one does.

## Known trade-offs (documented, not hidden)

- **DNA Center and self-signed certificates.** TLS verification is on
  by default. DNA Center commonly uses a self-signed certificate; if
  yours does, set `DNAC_VERIFY_TLS=false` until it has a proper
  certificate. The connector warns while it is off.
- **Demo database passwords.** `docker-compose.yml` binds every
  service to localhost only, and the Neo4j/Fuseki passwords are demo
  defaults (`agent-net-kg`) overridable with `NEO4J_PASSWORD` and
  `FUSEKI_ADMIN_PASSWORD`. Change them before exposing any service
  beyond localhost.
- **Batfish models configs, not live state.** A Batfish verification
  proves a proposed config change will not break reachability in the
  model. It will not catch a flapping link or a dying optic — that is
  what the live evidence (Suzieq, SNMP, the graph's own statuses) is
  for. Never treat a Batfish pass as proof the network is healthy.

## Dependencies

CI runs `pip-audit` on every push (see `.github/workflows/validate.yml`),
after upgrading pip first so the audit covers the project's own
dependencies rather than the runner's toolchain. It fails the build on
a known vulnerability in a dependency, so a vulnerable library cannot
ship silently.
