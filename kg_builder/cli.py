"""CLI: ``python -m kg_builder.cli <command>`` (or ``kg-load``).

Commands:
  load    discover topology from the enabled connectors and load it
  query   run a troubleshooting query against the graph
  doctor  check the backend connection and list connectors
"""

from __future__ import annotations

import argparse
import json
import sys

from . import queries as q
from .config import Config
from .connectors import REGISTRY
from .discovery import run_discovery
from .loader import ensure_memory_loaded, load_topology
from .store import get_store


def cmd_load(args, config: Config) -> int:
    if args.connectors:
        config.connectors = args.connectors
    if args.backend:
        config.backend = args.backend
    store = get_store(config)
    try:
        store.ensure_schema()
        topology = run_discovery(config)
        counts = load_topology(store, topology)
        print(
            f"loaded {counts['nodes']} nodes, "
            f"{counts['relationships']} relationships "
            f"({counts['skipped_relationships']} skipped) "
            f"into {config.backend} from: {', '.join(config.connectors)}"
        )
        if config.backend == "memory":
            print("Note: the memory backend lives only in this process — "
                  "use `query` or `kg-troubleshoot`, which load the "
                  "graph in-process, instead of loading separately.")
        return 0
    finally:
        store.close()


def cmd_query(args, config: Config) -> int:
    store = get_store(config)
    ensure_memory_loaded(config, store)
    try:
        if args.type == "blast-radius":
            result = q.blast_radius(store, args.id)
        elif args.type == "bridge":
            result = q.bridge_path(store, args.id)
        elif args.type == "bgp-flaps":
            result = q.bgp_flaps(store)
        elif args.type == "spof":
            result = q.single_points_of_failure(store)
        elif args.type == "session":
            result = q.agent_session(store, args.id)
        elif args.type == "verify":
            from .verify import verify_failover

            result = verify_failover(store, args.id, args.target)
        elif args.type == "change-impact":
            from .impact import change_impact

            result = change_impact(
                store, [x for x in args.id.split(",") if x])
        else:  # pragma: no cover - argparse restricts choices
            raise ValueError(args.type)
        print(json.dumps(result, indent=2, default=str))
        return 0
    finally:
        store.close()


def cmd_doctor(args, config: Config) -> int:
    try:
        store = get_store(config)
        rows = store.run("RETURN 1 AS ok", columns=["ok"])
        print(f"backend {config.backend}: OK (returned {rows})")
        store.close()
    except Exception as exc:  # noqa: BLE001 - doctor reports, never crashes
        print(f"backend {config.backend}: FAILED: {exc}")
        print("Is the database running? Try: docker compose up -d")
        return 1
    print(f"connectors available: {', '.join(sorted(REGISTRY))}")
    print(f"connectors enabled: {', '.join(config.connectors)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kg-load")
    sub = parser.add_subparsers(dest="command", required=True)

    p_load = sub.add_parser("load", help="discover and load topology")
    p_load.add_argument("--connectors", nargs="+", default=None)
    p_load.add_argument("--backend", choices=["falkor", "neo4j"], default=None)
    p_load.set_defaults(func=cmd_load)

    p_query = sub.add_parser("query", help="run a troubleshooting query")
    p_query.add_argument(
        "--type",
        required=True,
        choices=["blast-radius", "bridge", "bgp-flaps", "spof", "session",
                 "verify", "change-impact"],
    )
    p_query.add_argument("--id", default="",
                         help="change-impact: one node id, or several "
                         "comma-separated")
    p_query.add_argument("--target", default="",
                         help="verify: the proposed failover target")
    p_query.set_defaults(func=cmd_query)

    p_doctor = sub.add_parser("doctor", help="check backend + connectors")
    p_doctor.set_defaults(func=cmd_doctor)

    args = parser.parse_args(argv)
    config = Config.from_env()
    try:
        return args.func(args, config)
    except Exception as exc:  # noqa: BLE001 - CLI prints, never tracebacks
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
