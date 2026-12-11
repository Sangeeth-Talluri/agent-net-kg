# MCP Registry

The `kg-mcp` server is prepared for the official
[MCP Registry](https://registry.modelcontextprotocol.io/) (the metadata
repository for publicly accessible MCP servers). It is **not published
yet** — publishing is public and permanent per version, so it happens
only on an explicit go-ahead.

## What is ready

- [`server.json`](../server.json) — the registry entry, validated
  against the official schema
  (`https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json`).
  Name `io.github.Sangeeth-Talluri/agent-net-kg`, version `0.3.3`, a
  PyPI package (`agent-net-kg`, run with `uvx --from
  agent-net-kg[mcp] kg-mcp` over stdio), `KG_BACKEND`/`KG_CONNECTORS`
  as environment variables (defaults: `memory` / `demo`), and the
  project logo as the icon.
- The `mcp-name: io.github.Sangeeth-Talluri/agent-net-kg` ownership
  marker in [`README.md`](../README.md) (an HTML comment, so it does
  not show on the page). The registry cross-checks it against the
  published PyPI README.
- [`.github/workflows/publish-registry.yml`](../.github/workflows/publish-registry.yml)
  — the publish workflow, manual only (`workflow_dispatch`), using
  GitHub OIDC (no stored secrets) and a pinned, cosign-verified
  `mcp-publisher` binary. It validates `server.json` before logging
  in, then publishes.

## What has to happen first

1. **Publish `agent-net-kg` to PyPI.** The registry entry
   points at the PyPI package, so the package must exist there first
   (and its README must carry the `mcp-name:` marker). The publish
   workflow (`.github/workflows/publish-pypi.yml`) uses Trusted
   Publishing (OIDC, no stored token) and runs only when a GitHub
   release is published, after checking the release tag matches the
   `pyproject.toml` version. One-time setup: create a PyPI account,
   then Publishing -> Add a pending publisher with project
   `agent-net-kg`, owner `Sangeeth-Talluri`, repository
   `agent-net-kg`, workflow `publish-pypi.yml`, environment `pypi`.
   Publishing is a separate, public step and needs an explicit
   go-ahead — the release itself. Bump `server.json` to the same
   version as the release; the registry cannot be published before
   the PyPI package exists.
2. **Run the publish workflow** (Actions → Publish to MCP Registry →
   Run workflow). It publishes `server.json` as version 0.3.3.
3. **Check the listing** at
   `https://registry.modelcontextprotocol.io/v0/servers/io.github.Sangeeth-Talluri/agent-net-kg`
   (and that directories that ingest the registry pick it up).

## Notes

- The registry is in preview; breaking changes or data resets may
  occur before general availability. Each published version is
  immutable — a fix means a new version (and a new `server.json`
  version, which must change on every publish).
- The `modelcontextprotocol/servers` repo is reference implementations
  only now; community servers are not added there. The registry is
  the route.
- A local/stdio server is eligible: no hosted endpoint is required.
  The registry stores metadata; the code stays on PyPI.
