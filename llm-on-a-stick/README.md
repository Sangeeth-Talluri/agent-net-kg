# llm-on-a-stick entry: agent-net-kg tasks

Four tasks that test whether a model can use the agent-net-kg MCP
server (`kg-mcp`) to troubleshoot a network from its knowledge graph.
They are the benchmark entry for the project: the same retrieval
skills the project's own benchmark (`scripts/run_benchmark.py`) scores,
run against a live MCP server with canary values, so a memorised answer
cannot pass.

## The section

| Task | Tier | What the model must do |
|---|---|---|
| `kg-blast-radius` | basic (floor) | blast_radius on a degraded link; name the one service that breaks |
| `kg-bridge-path` | intermediate | bridge_path on a dependency; name the device and link on its path |
| `kg-spof` | advanced | spof; give a site's WAN circuit count |
| `kg-troubleshoot` | expert | verify_failover on a proposed fix; list exactly the checks that fail |

Every task is read-only (the MCP tools cannot write), asks for a small
machine-readable answer (`answer.json`, graded exactly), and carries
one `llm_judge` check on *how* the model worked.

## How the canary works

The graph is the demo plus a canary topology planted per run:

1. The task's `setup.sh` writes a `topology.json` (nodes + rels) into
   the run's work dir, using the run's canary values
   (`STICK_CANARY_LINK`, `STICK_CANARY_SERVICE`, …) as ids.
2. That file is mounted at `/canary` in the kg-mcp container
   (`services/agent-net-kg/compose.yaml`) and loaded by the new `file`
   connector (`kg_builder/connectors/file.py`, `KG_TOPOLOGY_FILE`).
   The setup restarts the container so the server loads the file; if
   the server starts fresh per attempt instead, the restart is a no-op
   and the fresh start loads it.
3. The task's `oracle.sh` runs the same query through the container's
   CLI (`python -m kg_builder.cli query …`) and writes `answer.json`.
   The oracle never hardcodes the answer: it reads the canary graph.

The canary topology is small and self-contained per task, with a
distractor (a second service, path, site or target) so the answer has
to come from a tool call, not a guess.

## The service

`services/agent-net-kg/` defines the `agent-net-kg` service: a Docker
image built from the repo's `Dockerfile` (the `kg-mcp` server over
stdio, memory backend, `demo` + `file` connectors), and the MCP block
naming the 7 tools the model is shown. The server speaks stdio, so the
service has no HTTP health check.

## Linting and validating

```bash
pip install llm-on-a-stick        # the `stick` CLI
stick task lint llm-on-a-stick/sections/agent-net-kg
stick task validate --tasks-dir llm-on-a-stick/sections/agent-net-kg kg-blast-radius
stick run --tasks-dir llm-on-a-stick/sections/agent-net-kg kg-blast-radius --model ollama/qwen3:14b
```

What is verified locally (2026-12-09) and what is not:

- **Verified:** all four `task.yaml` files validate against the
  framework's own `task.schema.json` (checked with `jsonschema`;
  `tests/test_llm_on_a_stick.py` does this whenever `llm_on_a_stick`
  is installed). The service, script and shell files are checked
  structurally in the same test (YAML parses, `bash -n` clean, the
  four tiers with exactly one `floor: true`).
- **`stick task lint` rejects the section name for now.** The
  framework's schema lists sections in an enum, and `agent-net-kg`
  is not in it. Adding the section upstream means adding it to that
  enum (`task.schema.json`) — that is part of the PR, not a problem
  with the tasks.
- **Script format confirmed against the framework's code** (not just
  the docs): a script's `capture` is a regex searched in the tool
  result's text, the first group becomes `{{ captured.x }}`; a string
  that is exactly one `{{ x }}` keeps that value's type; and
  `json_file_matches` compares numbers vs numeric strings loosely,
  so a captured circuit count of `"1"` matches the expected `1`.
- **Not verified here:** `stick task validate` / `stick run` (they
  need Docker, the lab services and the kg-mcp image). That is the
  step to run before contributing the section upstream.

## Upstreaming notes (to confirm before the PR)

- **The server must be reachable by the framework.** The sections
  use published MCP servers at pinned versions, run from the
  framework's own MCP image. agent-net-kg is not on PyPI yet, so
  upstreaming needs either a PyPI release (then `pip install
  agent-net-kg==0.3.2` gives the `kg-mcp` script) or a local/container
  server path in the framework. The service here is written for the
  published-server shape; the Dockerfile + compose file are the local
  run path.
- **The canary mount.** The compose file mounts
  `${STICK_WORKSPACE}` at `/canary`. That assumes the framework sets
  `STICK_WORKSPACE` to the run's work dir when it starts the service
  (it does set it for `setup.sh` and `oracle.sh`); confirm it is the
  same value at service-start time.
- **The restart.** `setup.sh` restarts the container with
  `docker compose restart … || true`. If the framework starts the MCP
  server fresh per attempt, the restart is unnecessary; if the server
  is long-lived, it is what loads the canary file.
- **The `file` connector is a general feature**, not benchmark-only:
  it loads any topology JSON file, so it is also useful for fixtures
  and one-off imports. It is tested in `tests/test_file_connector.py`.
