"""Agent tests: symptom -> service -> path -> hypothesis, all from
canned graph rows. No database, no LLM.
"""

import os
import subprocess
import sys

from agent.troubleshoot import troubleshoot
from tests.conftest import FakeStore


def _store_with_incident():
    store = FakeStore()
    store.rows = {
        "CONTAINS $q": [
            {"service": "svc:checkout", "name": "Checkout"},
        ],
        "RETURN d.id AS dep, d.status": [
            {"dep": "app:payment-api", "status": None,
             "labels": ["PaymentGateway"]},
            {"dep": "cloud:vpc-prod", "status": None, "labels": ["VPC"]},
            {"dep": "link:dx-ash-10g", "status": "degraded",
             "labels": ["DirectConnect", "CloudInterconnect", "Link"]},
        ],
        "FROM_SERVICE": [{"dep": "dep:checkout-payment"}],
        "HAS_NETWORK_PATH": [
            {"element": "device:fw-101", "labels": ["Firewall"],
             "status": "up"},
            {"element": "link:dx-ash-10g",
             "labels": ["DirectConnect", "CloudInterconnect", "Link"],
             "status": "degraded"},
        ],
        "IMPACTED_BY": [{"incident": "incident:2026-1209-01"}],
        "CAUSED_BY": [{"change": "change:dx-maint", "lastSeen": None}],
        "BGPPeer": [
            {"peer": "bgp:eqx-aws", "router": "device:eqx-router-01",
             "prefix": "prefix:aws-prod"},
        ],
        "CloudInterconnect) WHERE": [{"link": "link:er-ash-10g"}],
    }
    return store


def test_agent_finds_service_and_root_cause():
    report = troubleshoot(_store_with_incident(), "checkout latency")
    assert report["service"] == "svc:checkout"
    assert any("dx-ash-10g" in h for h in report["hypotheses"])
    assert any("change:dx-maint" in h for h in report["hypotheses"])
    assert "link:er-ash-10g" in report["recommended_action"]


def test_agent_handles_unknown_symptom():
    store = FakeStore()
    report = troubleshoot(store, "something nobody named")
    assert report["service"] is None
    assert "No service" in report["hypotheses"][0]


def _run_cli(*args):
    env = dict(os.environ, KG_BACKEND="memory", KG_CONNECTORS="demo")
    return subprocess.run(  # noqa: PLW1510 - returncode asserted by caller
        [sys.executable, "-m", "agent.troubleshoot", *args],
        capture_output=True, text=True, env=env, timeout=60,
    )


def test_cli_memory_backend_loads_in_process():
    # Regression: the memory backend lives only in this process, so the
    # CLI must load discovery itself — a separate `load` cannot feed it.
    proc = _run_cli("checkout latency")
    assert proc.returncode == 0, proc.stderr
    assert "Service: svc:checkout" in proc.stdout
    assert "Fail over from link:dx-ash-10g" in proc.stdout


def test_cli_verify_flag():
    proc = _run_cli("checkout latency", "--verify")
    assert proc.returncode == 0, proc.stderr
    assert "Verification: PASS" in proc.stdout
    assert "target_healthy" in proc.stdout
