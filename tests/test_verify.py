"""Verification tests: graph failover checks on real data, and the
Batfish wrapper against a fake session (no Batfish server here)."""

import argparse
import json

from kg_builder import verify as v
from kg_builder.cli import cmd_query
from kg_builder.config import Config
from kg_builder.discovery import run_discovery
from kg_builder.loader import load_topology
from kg_builder.store import MemoryStore


def _store(*connectors):
    cfg = Config(backend="memory", connectors=list(connectors))
    store = MemoryStore(cfg)
    load_topology(store, run_discovery(cfg))
    return store


def test_verify_demo_failover_ok():
    store = _store("demo")
    result = v.verify_failover(store, "link:dx-ash-10g", "link:er-ash-10g")
    assert result["ok"]
    assert all(c["ok"] for c in result["checks"])
    assert {c["name"] for c in result["checks"]} == {
        "target_exists", "target_healthy", "target_is_link",
        "target_independent"}


def test_verify_missing_target():
    store = _store("demo")
    result = v.verify_failover(store, "link:dx-ash-10g", "link:nope")
    assert not result["ok"]
    failed = {c["name"] for c in result["checks"] if not c["ok"]}
    assert "target_exists" in failed


def test_verify_unhealthy_target():
    # mpls-dc is degraded in the datacenter dataset.
    store = _store("datacenter")
    result = v.verify_failover(store, "link:mpls-b201", "link:mpls-dc")
    assert not result["ok"]
    failed = {c["name"] for c in result["checks"] if not c["ok"]}
    assert failed == {"target_healthy"}


def test_verify_dependent_target():
    # vpc-prod depends on dx-ash-10g and is not a link.
    store = _store("demo")
    result = v.verify_failover(store, "link:dx-ash-10g", "cloud:vpc-prod")
    assert not result["ok"]
    failed = {c["name"] for c in result["checks"] if not c["ok"]}
    assert {"target_is_link", "target_independent"} <= failed


def test_cli_verify_query(capsys):
    cfg = Config(backend="memory", connectors=["demo"])
    args = argparse.Namespace(type="verify", id="link:dx-ash-10g",
                              target="link:er-ash-10g")
    assert cmd_query(args, cfg) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert {c["name"] for c in out["checks"]} == {
        "target_exists", "target_healthy", "target_is_link",
        "target_independent"}


def test_parse_failover():
    assert v.parse_failover(
        "Fail over from link:dx-ash-10g to healthy interconnect "
        "link:er-ash-10g, then confirm the dependency path recovers."
    ) == ("link:dx-ash-10g", "link:er-ash-10g")
    assert v.parse_failover("Escalate with the evidence above.") is None


class _FakeFrame:
    def __init__(self, records):
        self._records = records
        self.empty = not records

    def to_dict(self, orient):
        assert orient == "records"
        return self._records


class _FakeAnswer:
    def __init__(self, frame):
        self._frame = frame

    def answer(self):
        return self

    def frame(self):
        return self._frame


class _FakeQuery:
    def __init__(self, frame):
        self._frame = frame
        self.calls = []

    def differentialReachability(self, **kwargs):
        self.calls.append(("differentialReachability", kwargs))
        return _FakeAnswer(self._frame)

    def reachability(self, **kwargs):
        self.calls.append(("reachability", kwargs))
        return _FakeAnswer(self._frame)


class _FakeSession:
    def __init__(self, frame):
        self.q = _FakeQuery(frame)
        self.networks = []

    def set_network(self, name):
        self.networks.append(name)

    def init_snapshot(self, path, name=None):
        return name


def test_batfish_no_change_is_ok():
    session = _FakeSession(_FakeFrame([]))
    verifier = v.BatfishVerifier(session=session)
    result = verifier.verify_change("/snap/base", "/snap/candidate")
    assert result["ok"] and result["changed_flows"] == []
    assert result["base_snapshot"] == "base"
    assert result["candidate_snapshot"] == "candidate"
    assert session.networks == ["agent-net-kg"]


def test_batfish_changed_flow_fails():
    session = _FakeSession(_FakeFrame([
        {"Flow": "10.1.0.10 -> 10.2.0.44", "Action": "drop"}]))
    verifier = v.BatfishVerifier(session=session)
    result = verifier.verify_change("/snap/base", "/snap/candidate")
    assert not result["ok"]
    assert len(result["changed_flows"]) == 1


def test_batfish_reachability():
    session = _FakeSession(_FakeFrame([{"Flow": "10.1.0.10 -> 10.2.0.44"}]))
    verifier = v.BatfishVerifier(session=session)
    assert verifier.check_reachability("10.1.0.10", "10.2.0.44")["reachable"]


def test_batfish_needs_pybatfish_without_session():
    import importlib.util

    import pytest

    if importlib.util.find_spec("pybatfish") is not None:
        pytest.skip("pybatfish is installed; the no-pybatfish path "
                    "cannot be exercised here")
    verifier = v.BatfishVerifier()
    try:
        verifier.verify_change("/snap/base", "/snap/candidate")
    except RuntimeError as exc:
        assert "batfish extra" in str(exc)
    else:
        raise AssertionError("expected RuntimeError without pybatfish")
