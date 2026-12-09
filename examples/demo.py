"""End-to-end demo: load the demo topology and troubleshoot it.

Requires a running backend (``docker compose up -d``), then:

    pip install -e ".[falkor]"
    python examples/demo.py
"""

from __future__ import annotations

from agent.troubleshoot import troubleshoot
from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.loader import load_topology
from kg_builder.store import get_store


def main() -> None:
    config = Config.from_env()
    store = get_store(config)
    try:
        store.ensure_schema()
        topology = run_discovery(config)
        counts = load_topology(store, topology)
        print(f"loaded: {counts}")
        report = troubleshoot(store, "checkout latency")
        print(f"service: {report['service']}")
        for hypothesis in report["hypotheses"]:
            print(f"  - {hypothesis}")
        print(f"recommended: {report['recommended_action']}")
    finally:
        store.close()


if __name__ == "__main__":
    main()
