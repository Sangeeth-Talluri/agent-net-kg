#!/usr/bin/env python3
"""Scored benchmark: the 10 troubleshooting queries against ground
truth, on the Acme, campus, and data-center datasets.

Each task is a query with a known-correct answer on a known dataset.
Score is exact-set match (1 point) plus an F1 column for near-misses,
so a partial answer still shows up. The benchmark measures the
pipeline's retrieval — the queries, the loader, the memory backend —
not any LLM: the same ground truth is what the agent's hypotheses
stand on.

Run: python scripts/run_benchmark.py
Exit code is 0 only when every task scores 1.0. CI runs this.

Ground truth was established by running the queries and reading the
data, not by guessing: see BENCHMARKS.md for the derivation of each
expected set.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from kg_builder import queries as q
from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore

# Pinned clock: lastSeen values are fixed dates, so staleness is
# deterministic only against a fixed "now".
NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)


def _load(*connectors: str) -> MemoryStore:
    cfg = Config(backend="memory", connectors=list(connectors))
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def _f1(got: set, want: set) -> float:
    if not got and not want:
        return 1.0
    if not got or not want:
        return 0.0
    tp = len(got & want)
    return 2 * tp / (len(got) + len(want))


TASKS = [
    {
        "name": "blast_radius",
        "dataset": "demo",
        "run": lambda s: set(q.blast_radius(s, "link:dx-ash-10g")["things"]),
        "want": {"app:checkout-api", "app:payment-api", "cloud:vpc-prod",
                 "svc:checkout"},
    },
    {
        "name": "service_path",
        "dataset": "demo",
        "run": lambda s: set(q.service_path(s, "svc:checkout", "app:payment-api")),
        "want": {"svc:checkout", "app:payment-api"},
    },
    {
        "name": "bridge_path",
        "dataset": "demo",
        "run": lambda s: {r["element"] for r in
                          q.bridge_path(s, "dep:checkout-payment")},
        "want": {"link:circuit-101-ispA", "device:cloud-rtr-aws",
                 "link:dx-ash-10g", "device:eqx-router-01", "device:fw-101",
                 "device:sdwan-101"},
    },
    {
        "name": "spof",
        "dataset": "demo+campus+datacenter",
        "run": lambda s: {r["site"] for r in q.single_points_of_failure(s)},
        "want": {"site:NorthCampus", "site:Branch201"},
    },
    {
        "name": "blast_radius_datacenter",
        "dataset": "datacenter",
        "run": lambda s: set(q.blast_radius(s, "link:mpls-dc")["things"]),
        "want": {"app:inventory-db", "app:order-api", "device:fw-dc",
                 "device:leaf-01", "device:leaf-02", "device:rtr-dc",
                 "device:rtr-west", "device:spine-01", "device:spine-02",
                 "device:sw-west", "server:api-01", "server:db-01",
                 "svc:OrderService"},
    },
    {
        "name": "bridge_path_datacenter",
        "dataset": "datacenter",
        "run": lambda s: {r["element"] for r in
                          q.bridge_path(s, "dep:dep-order-inventory")},
        "want": {"device:leaf-02", "device:spine-01", "device:rtr-dc",
                 "link:mpls-dc"},
    },
    {
        "name": "what_changed",
        "dataset": "demo",
        "run": lambda s: {r["change"] for r in
                          q.what_changed(s, "incident:2026-1209-01")},
        "want": {"change:dx-maint"},
    },
    {
        "name": "firewall_rules",
        "dataset": "demo",
        "run": lambda s: {(r["firewall"], r["rule"], r["action"]) for r in
                          q.firewall_rules(s, "net:subnet-branch")},
        "want": {("device:fw-101", "rule:checkout-pay", "allow")},
    },
    {
        "name": "bgp_flaps",
        "dataset": "demo",
        "run": lambda s: {(r["peer"], r["router"], r["prefix"]) for r in
                          q.bgp_flaps(s)},
        "want": {("bgp:eqx-aws", "device:eqx-router-01", "prefix:aws-prod")},
    },
    {
        "name": "carrier_blast_radius",
        "dataset": "demo",
        "run": lambda s: {r["site"] for r in
                          q.carrier_blast_radius(s, "carrier:isp-a")},
        "want": set(),
    },
    {
        "name": "mtu_mismatch",
        "dataset": "demo",
        "run": lambda s: {r["interface"] for r in
                          q.mtu_mismatch(s, "svc:checkout")},
        "want": set(),
    },
    {
        "name": "agent_session",
        "dataset": "demo",
        "run": lambda s: {(r["hypothesis"], r["rootCause"]) for r in
                          q.agent_session(s, "session:01")},
        "want": {("hyp:bgp-flap", "root:dx-bgp")},
    },
    {
        "name": "bridge_path_custom_kg",
        "dataset": "custom-kg",
        "run": lambda s: {r["element"] for r in
                          q.bridge_path(s, "dep:svc-checkout-app-payment")},
        "want": {"device:web-01", "link:web-api", "device:api-01"},
    },
    {
        "name": "bridge_path_runtime_kg",
        "dataset": "runtime-kg",
        "run": lambda s: {r["element"] for r in
                          q.bridge_path(s, "dep:svc-checkout-app-payment")},
        "want": {"device:ingress-01", "link:ingress-api", "device:api-01"},
    },
    {
        "name": "stale_nodes",
        "dataset": "demo",
        "run": lambda s: {r["id"] for r in q.stale_nodes(s, days=7, now=NOW)},
        "want": {"device:ap-101-01"},
    },
    {
        "name": "change_impact_demo",
        "dataset": "demo",
        # (dependency hit, failover candidate) pairs for taking down
        # the degraded Direct Connect: the checkout -> payment
        # dependency is hit, and ExpressRoute is the way around.
        "run": lambda s: {
            (d["dependency"], c)
            for d in _impact(s, ["link:dx-ash-10g"])["affected_dependencies"]
            for c in d["failover_candidates"]},
        "want": {("dep:checkout-payment", "link:er-ash-10g")},
    },
]


def _impact(store, node_ids):
    from kg_builder.impact import change_impact

    return change_impact(store, node_ids)


def _load_custom_kg() -> MemoryStore:
    fixtures = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
    cfg = Config(
        backend="memory", connectors=["custom-kg", "file"],
        service_graph_file=str(fixtures / "custom-service-graph.json"),
        service_mapping_file=str(fixtures / "custom-service-mapping.yaml"),
        topology_file=str(fixtures / "custom-network.json"),
    )
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def _load_runtime_kg() -> MemoryStore:
    fixtures = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
    cfg = Config(
        backend="memory", connectors=["custom-kg", "file"],
        service_graph_file=str(fixtures / "runtime-service-graph.json"),
        service_mapping_file=str(fixtures / "runtime-service-mapping.yaml"),
        topology_file=str(fixtures / "runtime-network.json"),
    )
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def main() -> int:
    stores = {
        "demo": _load("demo"),
        "datacenter": _load("datacenter"),
        "demo+campus+datacenter": _load("demo", "campus", "datacenter"),
        "custom-kg": _load_custom_kg(),
        "runtime-kg": _load_runtime_kg(),
    }
    print("| task | dataset | exact | F1 |")
    print("|---|---|---|---|")
    total = 0.0
    for task in TASKS:
        got = task["run"](stores[task["dataset"]])
        want = task["want"]
        exact = got == want
        f1 = _f1(got, want)
        total += 1.0 if exact else 0.0
        mark = "✓" if exact else "✗"
        print(f"| {task['name']} | {task['dataset']} | {mark} | {f1:.2f} |")
        if not exact:
            print(f"  got:  {sorted(got)}")
            print(f"  want: {sorted(want)}")
    print(f"\nScore: {int(total)}/{len(TASKS)} exact")
    return 0 if total == len(TASKS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
