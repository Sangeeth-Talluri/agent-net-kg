"""Verify a proposed fix before applying it.

Two layers, because "verified" means different things at different
levels:

1. **Graph verification** (`verify_failover`) — pure, needs no other
   system. It checks the failover target exists, is healthy, is a
   plausible target (a link or cloud interconnect), and does not itself
   depend on the failing node. This runs anywhere the graph runs, and
   the agent's `--verify` flag uses it.

2. **Batfish verification** (`BatfishVerifier`) — config verification.
   Batfish models device *configs*, not live state: it proves a proposed
   config change will not break reachability, by snapshotting the
   configs before and after and diffing the answers
   (`differentialReachability`). It will not catch a flapping link or a
   dying optic — that is what the graph's live evidence is for. Needs a
   Batfish server (default http://localhost:9997) and the optional
   `batfish` extra: ``pip install -e ".[batfish]"``.
"""

from __future__ import annotations

import re

from . import queries as q
from .store import GraphStore

_FAILOVER_RE = re.compile(
    r"Fail over from (\S+) to healthy interconnect (\S+),")


def parse_failover(recommended_action: str) -> tuple[str, str] | None:
    """Parse the agent's failover recommendation into (from, to).
    Returns None when the recommendation is not a failover."""
    match = _FAILOVER_RE.search(recommended_action or "")
    return (match.group(1), match.group(2)) if match else None


def verify_failover(store: GraphStore, failing_id: str,
                    target_id: str) -> dict:
    """Check a failover (failing link -> target link) against the graph.

    Checks: the target exists; the target is up; the target is a link
    or cloud interconnect; the target does not depend (transitively) on
    the failing node, so the failover does not route around a fault
    through the fault itself.
    """
    checks = []
    target = q.get_node(store, target_id)
    checks.append({
        "name": "target_exists",
        "ok": target is not None,
        "detail": f"{target_id} {'found' if target else 'not in the graph'}",
    })
    status = (target or {}).get("status")
    checks.append({
        "name": "target_healthy",
        "ok": status == "up",
        "detail": f"{target_id} status is {status!r}",
    })
    labels = (target or {}).get("labels") or []
    checks.append({
        "name": "target_is_link",
        "ok": bool(set(labels) & {"Link", "CloudInterconnect"}),
        "detail": f"{target_id} labels: {labels}",
    })
    radius = q.blast_radius(store, failing_id)
    depends = target_id in radius["things"]
    checks.append({
        "name": "target_independent",
        "ok": not depends,
        "detail": (f"{target_id} depends on {failing_id}"
                   if depends else
                   f"{target_id} does not depend on {failing_id}"),
    })
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


class BatfishVerifier:
    """Verify a proposed config change with Batfish.

    Pattern (from the Batfish docs): snapshot the current configs as
    ``base``, copy them, apply the proposed change to the copy,
    snapshot as ``candidate``, then run the same questions on both and
    diff. ``differentialReachability`` returns only the flows whose
    verdict changed — an empty result means the change breaks nothing
    Batfish can see.

    ``session`` is injectable so tests can pass a fake; otherwise a
    pybatfish Session is created lazily (pybatfish is an optional
    dependency).
    """

    def __init__(self, host: str = "localhost",
                 network: str = "agent-net-kg", session=None):
        self.host = host
        self.network = network
        self._session = session

    def _client(self):
        if self._session is not None:
            return self._session
        try:
            from pybatfish.client.session import Session
        except ImportError as exc:
            raise RuntimeError(
                "Batfish verification needs the batfish extra: "
                "pip install -e \".[batfish]\""
            ) from exc
        return Session(host=self.host)

    def verify_change(self, base_snapshot_dir: str,
                      candidate_snapshot_dir: str,
                      headers: dict | None = None) -> dict:
        """Diff reachability between two config snapshots.

        Returns the flows whose reachability verdict changed and the
        routes that differ. Empty lists mean the proposed change breaks
        nothing Batfish can model.
        """
        bf = self._client()
        bf.set_network(self.network)
        base = bf.init_snapshot(base_snapshot_dir, name="base")
        candidate = bf.init_snapshot(candidate_snapshot_dir,
                                     name="candidate")
        diff = bf.q.differentialReachability(
            referenceSnapshot=base, snapshot=candidate,
            headers=headers or {}).answer().frame()
        changed = diff.to_dict("records") if diff is not None else []
        return {
            "ok": not changed,
            "changed_flows": changed,
            "base_snapshot": base,
            "candidate_snapshot": candidate,
        }

    def check_reachability(self, src_ip: str, dst_ip: str,
                           dst_port: int = 443) -> dict:
        """Can src_ip reach dst_ip:dst_port? (Batfish, current snapshot.)"""
        bf = self._client()
        try:
            from pybatfish.datamodel.flow import HeaderConstraints

            headers = HeaderConstraints(srcIps=src_ip, dstIps=dst_ip,
                                        ipProtocols=["tcp"],
                                        dstPorts=[dst_port])
        except ImportError:
            # Fake session in tests: a plain dict carries the same data.
            headers = {"srcIps": src_ip, "dstIps": dst_ip,
                       "ipProtocols": ["tcp"], "dstPorts": [dst_port]}
        frame = bf.q.reachability(
            headers=headers, actions="SUCCESS").answer().frame()
        reachable = frame is not None and not frame.empty
        return {"reachable": reachable,
                "flows": frame.to_dict("records") if reachable else []}
