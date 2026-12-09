# Benchmarks

The 10 troubleshooting queries, scored against ground truth on the two
built-in datasets. This is a retrieval benchmark, not an LLM benchmark:
it measures whether the pipeline (connectors → loader → graph → query)
returns the right answers. The agent's hypotheses stand on these
queries, so a wrong answer here is a wrong root cause downstream.

## Run it

```bash
python scripts/run_benchmark.py
```

Score is exact-set match per task (1 point) plus an F1 column for
near-misses. Exit code is 0 only when every task scores 1.0. CI runs
it on every push.

Current score: **11/11 exact** (v0.2.0).

## Tasks

| # | Task | Dataset | Expected result | Why it matters |
|---|---|---|---|---|
| 1 | `blast_radius` | demo | things `{checkout-api, payment-api, vpc-prod, checkout}`; services `{checkout}` | The core "what breaks?" query |
| 2 | `service_path` | demo | `{svc:checkout, app:payment-api}` | The agent's first hop from a symptom |
| 3 | `bridge_path` | demo | the 6 elements of `dep:checkout-payment` | The bridge — the project's point |
| 4 | `spof` | demo + campus | `{site:NorthCampus}` | Acme is redundant; the campus is not |
| 5 | `what_changed` | demo | `{change:dx-maint}` | Change is suspect #1 |
| 6 | `firewall_rules` | demo | `{(fw-101, checkout-pay, allow)}` | Is a rule blocking the path? |
| 7 | `bgp_flaps` | demo | `{(bgp:eqx-aws, eqx-router-01, aws-prod)}` | The flapping peer, with its prefix |
| 8 | `carrier_blast_radius` | demo | `{}` (empty — no down circuit on ISP-A) | Empty is a correct answer, not a bug |
| 9 | `mtu_mismatch` | demo | `{}` (the demo has no interfaces) | Same: empty is correct |
| 10 | `agent_session` | demo | `{(hyp:bgp-flap, root:dx-bgp)}` | The agent's memory of what it concluded |
| 11 | `stale_nodes` | demo | `{device:ap-101-01}` | Only the AP is older than 7 days |

Ground truth was established by running the queries and reading the
data, not by guessing. Task 4 is deliberately cross-dataset: the SPOF
query must return the campus and *not* any Acme site. Task 11 pins the
clock to 2026-12-09T12:00:00Z (the `now` parameter on `stale_nodes`),
because `lastSeen` values are fixed dates and staleness would otherwise
drift with the real date.

## Adding a task

1. Add a row to `TASKS` in `scripts/run_benchmark.py`: a name, a
   dataset, a `run` lambda that returns a set, and the expected set.
2. Document the derivation in the table above.
3. Keep the count small and the expectations exact: a benchmark with
   fuzzy ground truth is worse than no benchmark.

## Beyond this benchmark

This scores the pipeline on fixed datasets. The next step for the
project is an external, harder benchmark: **llm-on-a-stick**, an
MCP-first network-engineering benchmark with tasks on NetBox, Nautobot,
Suzieq, and Batfish. Entering it would test the MCP server against
tasks the project did not write itself. See the roadmap for the plan.
