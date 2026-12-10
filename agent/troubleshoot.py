"""Rule-based troubleshooting agent.

Given a symptom in plain words ("checkout latency", "payment timeout"),
the agent:

1. finds the service whose name matches the symptom,
2. walks its dependency chain,
3. crosses the bridge (ServiceDependency -> NetworkPath) to the network
   path carrying it,
4. checks every hop's status,
5. asks what changed on the path,
6. forms hypotheses from the evidence and recommends an action.

No LLM is involved: every conclusion cites the graph rows behind it.
Add ``--llm`` to also get a natural-language summary from a hosted
model — Replicate by default (needs REPLICATE_API_TOKEN), or Gemini
with ``--llm-provider gemini`` (needs GEMINI_API_KEY).
"""

from __future__ import annotations

import argparse
import json

from kg_builder import queries as q
from kg_builder.config import Config
from kg_builder.loader import ensure_memory_loaded
from kg_builder.store import GraphStore, get_store

UNHEALTHY = {"down", "degraded", "flapping"}


def _find_service(store: GraphStore, symptom: str) -> dict | None:
    for word in symptom.lower().split():
        if len(word) < 3:
            continue
        rows = store.run(
            "MATCH (s:BusinessService) "
            "WHERE toLower(s.id) CONTAINS $q OR toLower(s.name) CONTAINS $q "
            "RETURN s.id AS service, s.name AS name LIMIT 1",
            {"q": word},
            columns=["service", "name"],
        )
        if rows:
            return rows[0]
    return None


def _dependency_chain(store: GraphStore, service_id: str) -> list[dict]:
    return store.run(
        "MATCH (s {id: $id})-[:DEPENDS_ON*1..]->(d) "
        "RETURN d.id AS dep, d.status AS status, labels(d) AS labels",
        {"id": service_id},
        columns=["dep", "status", "labels"],
    )


def troubleshoot(store: GraphStore, symptom: str) -> dict:
    service = _find_service(store, symptom)
    if service is None:
        return {
            "symptom": symptom,
            "service": None,
            "hypotheses": ["No service in the graph matches this symptom."],
            "recommended_action": "Check the service name, or load more topology.",
        }

    service_id = service["service"]
    chain = _dependency_chain(store, service_id)
    hop_ids = {row["dep"] for row in chain}
    unhealthy = [row for row in chain if (row.get("status") or "") in UNHEALTHY]

    # Cross the bridge: service dependencies -> network paths.
    deps = store.run(
        "MATCH (dep:ServiceDependency)-[:FROM_SERVICE]->(s {id: $id}) "
        "RETURN dep.id AS dep",
        {"id": service_id},
        columns=["dep"],
    )
    bridge_paths = {}
    for dep in deps:
        bridge_paths[dep["dep"]] = q.bridge_path(store, dep["dep"])
        for hop in bridge_paths[dep["dep"]]:
            hop_ids.add(hop["element"])
            if (hop.get("status") or "") in UNHEALTHY:
                unhealthy.append(
                    {"dep": hop["element"], "status": hop["status"],
                     "labels": hop.get("labels", [])}
                )

    # What changed? Find incidents hitting this service first.
    incidents = store.run(
        "MATCH (s {id: $id})-[:IMPACTED_BY]->(i:Incident) "
        "RETURN i.id AS incident",
        {"id": service_id},
        columns=["incident"],
    )
    changes = []
    for incident in incidents:
        changes.extend(q.what_changed(store, incident["incident"]))

    # BGP flaps whose router sits on this path.
    hypotheses = []
    for hop in unhealthy:
        labels = hop.get("labels") or []
        if "CloudInterconnect" in labels or "Link" in labels:
            hypotheses.append(
                f"Degraded link {hop['dep']} ({hop['status']}) on the path"
            )
        else:
            hypotheses.append(
                f"Unhealthy hop {hop['dep']} ({hop['status']}) on the path"
            )
    for flap in q.bgp_flaps(store):
        if flap["router"] in hop_ids:
            hypotheses.append(
                f"BGP peer {flap['peer']} flapping on {flap['router']} "
                f"(prefix {flap['prefix']})"
            )
    for change in changes:
        hypotheses.append(f"Recent change {change['change']} on the path")
    hypotheses = list(dict.fromkeys(hypotheses))  # same hop, seen twice
    if not hypotheses:
        hypotheses.append(
            "No unhealthy hop found on the dependency path — "
            "the fault may be in the application itself."
        )

    # Recommendation: fail over if a healthy interconnect exists.
    action = "Escalate with the evidence above."
    degraded_links = [h for h in unhealthy if "Link" in (h.get("labels") or [])]
    if degraded_links:
        healthy = store.run(
            "MATCH (l:CloudInterconnect) WHERE l.status = 'up' "
            "RETURN l.id AS link",
            columns=["link"],
        )
        if healthy:
            action = (
                f"Fail over from {degraded_links[0]['dep']} to healthy "
                f"interconnect {healthy[0]['link']}, then confirm the "
                "dependency path recovers."
            )

    return {
        "symptom": symptom,
        "service": service_id,
        "service_name": service.get("name"),
        "dependency_chain": [row["dep"] for row in chain],
        "bridge_paths": bridge_paths,
        "unhealthy_hops": unhealthy,
        "changes": changes,
        "hypotheses": hypotheses,
        "recommended_action": action,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kg-troubleshoot")
    parser.add_argument("symptom", help='e.g. "checkout latency"')
    parser.add_argument("--llm", action="store_true",
                        help="also summarize with a hosted LLM "
                             "(see --llm-provider)")
    parser.add_argument("--llm-provider", default=None,
                        choices=["replicate", "gemini"],
                        help="LLM backend for --llm (default: LLM_PROVIDER "
                             "env, or replicate)")
    parser.add_argument("--verify", action="store_true",
                        help="verify a failover recommendation against "
                             "the graph before trusting it")
    args = parser.parse_args(argv)

    config = Config.from_env()
    if args.llm_provider:
        config.llm_provider = args.llm_provider
    store = get_store(config)
    ensure_memory_loaded(config, store)
    try:
        report = troubleshoot(store, args.symptom)
    except Exception as exc:  # noqa: BLE001 - CLI prints, never tracebacks
        print(f"error: {exc}")
        print("Is the database running? Try: docker compose up -d")
        return 1
    finally:
        store.close()

    print(f"Symptom: {report['symptom']}")
    print(f"Service: {report.get('service') or 'not found'}")
    for h in report["hypotheses"]:
        print(f"  - hypothesis: {h}")
    print(f"Recommended: {report['recommended_action']}")
    if args.verify:
        from kg_builder.verify import parse_failover, verify_failover

        failover = parse_failover(report["recommended_action"])
        if failover is None:
            print("Verification: nothing to verify — the recommendation "
                  "is not a failover.")
        else:
            verdict = verify_failover(store, *failover)
            print(f"Verification: {'PASS' if verdict['ok'] else 'FAIL'}")
            for check in verdict["checks"]:
                mark = "✓" if check["ok"] else "✗"
                print(f"  {mark} {check['name']}: {check['detail']}")
    if args.llm:
        from .llm import summarize

        print()
        try:
            print(summarize(report, config))
        except RuntimeError as exc:
            print(f"error: {exc}")
            return 1
    print()
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
