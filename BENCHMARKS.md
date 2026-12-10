# Benchmarks

The 10 troubleshooting queries, scored against ground truth on the three
built-in datasets, plus the bridge on a custom service graph. This is a
retrieval benchmark, not an LLM benchmark:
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

Current score: **16/16 exact** (unreleased: v0.3.0 + service-graph adapters + runtime shape + change impact).

## Tasks

| # | Task | Dataset | Expected result | Why it matters |
|---|---|---|---|---|
| 1 | `blast_radius` | demo | things `{checkout-api, payment-api, vpc-prod, checkout}`; services `{checkout}` | The core "what breaks?" query |
| 2 | `service_path` | demo | `{svc:checkout, app:payment-api}` | The agent's first hop from a symptom |
| 3 | `bridge_path` | demo | the 6 elements of `dep:checkout-payment` | The bridge — the project's point |
| 4 | `spof` | demo + campus + datacenter | `{site:NorthCampus, site:Branch201}` | Two single-circuit sites across three datasets; Acme's sites are redundant, the two DCs have MPLS + DCI |
| 5 | `blast_radius_datacenter` | datacenter | the 13 things depending on `link:mpls-dc`, services `{svc:OrderService}` | The inter-DC link carries the order service — the data-center dataset's ground truth |
| 6 | `bridge_path_datacenter` | datacenter | the 4 elements of `dep:dep-order-inventory` | The bridge works on the third dataset too |
| 7 | `what_changed` | demo | `{change:dx-maint}` | Change is suspect #1 |
| 8 | `firewall_rules` | demo | `{(fw-101, checkout-pay, allow)}` | Is a rule blocking the path? |
| 9 | `bgp_flaps` | demo | `{(bgp:eqx-aws, eqx-router-01, aws-prod)}` | The flapping peer, with its prefix |
| 10 | `carrier_blast_radius` | demo | `{}` (empty — no down circuit on ISP-A) | Empty is a correct answer, not a bug |
| 11 | `mtu_mismatch` | demo | `{}` (the demo has no interfaces) | Same: empty is correct |
| 12 | `agent_session` | demo | `{(hyp:bgp-flap, root:dx-bgp)}` | The agent's memory of what it concluded |
| 13 | `stale_nodes` | demo | `{device:ap-101-01}` | Only the AP is older than 7 days |
| 14 | `bridge_path_custom_kg` | custom-kg (fixture) | the 3 elements of `dep:svc-checkout-app-payment` (`device:web-01`, `link:web-api`, `device:api-01`) | The bridge builder joins a custom service graph to a file-loaded network — the adapter story, scored |
| 15 | `bridge_path_runtime_kg` | runtime-kg (fixture) | the 3 elements of `dep:svc-checkout-app-payment` (`device:ingress-01`, `link:ingress-api`, `device:api-01`) | The same bridge on a service-oriented KG with runtime platforms and telemetry — the runtime shape, scored |
| 16 | `change_impact_demo` | demo | the (`dep:checkout-payment`, `link:er-ash-10g`) pair | Change impact: taking down the degraded Direct Connect hits the checkout → payment dependency, and ExpressRoute is the failover — the value beyond troubleshooting, scored |

Ground truth was established by running the queries and reading the
data, not by guessing. Task 4 is deliberately cross-dataset: the SPOF
query must return the campus and the branch and *not* any Acme site or
either data center (each DC has two circuits: MPLS + DCI). Task 13 pins
the clock to 2026-12-09T12:00:00Z (the `now` parameter on `stale_nodes`),
because `lastSeen` values are fixed dates and staleness would otherwise
drift with the real date. Task 14 loads the custom-KG fixture
(`tests/fixtures/custom-service-graph.json` +
`custom-service-mapping.yaml`) together with the network fixture
(`custom-network.json`) and scores the bridge the builder materializes
for the checkout → payment dependency. Task 15 is the same proof on
the runtime fixture (`runtime-service-graph.json` +
`runtime-service-mapping.yaml` + `runtime-network.json`): a
service-oriented KG where each service carries its runtime platform,
its telemetry, and its upstream / downstream / database dependencies.
The bridge joins checkout → payment (both have a device host through
their endpoints); payment → inventory-db does not bridge, because the
database runs on a platform rather than a device — the dependency
stays a plain `dependsOn`, and the benchmark scores that the bridge
does not invent a path for it.

## Adding a task

1. Add a row to `TASKS` in `scripts/run_benchmark.py`: a name, a
   dataset, a `run` lambda that returns a set, and the expected set.
2. Document the derivation in the table above.
3. Keep the count small and the expectations exact: a benchmark with
   fuzzy ground truth is worse than no benchmark.

## Beyond this benchmark

This scores the pipeline on fixed datasets. The external, harder
benchmark is **llm-on-a-stick**, an MCP-first network-engineering
benchmark. The repo now ships a task section for it under
`llm-on-a-stick/` — four tasks that run against the project's own MCP
server, ready to lint and validate with the `stick` CLI, and a PR
template for contributing the section upstream. See
`llm-on-a-stick/README.md`.
