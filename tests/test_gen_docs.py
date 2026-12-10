"""Generated-docs determinism: the docs generator must render the same
page on every run. A blank node's rdflib id is a fresh hash on every
parse, so rendering one (an owl:unionOf domain/range) makes the page
non-deterministic and the CI docs job fails on every run."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_gen_docs_is_deterministic():
    subprocess.run(
        [sys.executable, "scripts/gen_docs.py"],
        cwd=ROOT, capture_output=True, text=True, check=True)
    page_a = (ROOT / "docs" / "site" / "index.html").read_text()
    subprocess.run(
        [sys.executable, "scripts/gen_docs.py"],
        cwd=ROOT, capture_output=True, text=True, check=True)
    page_b = (ROOT / "docs" / "site" / "index.html").read_text()
    assert page_a == page_b
    # Union domains/ranges render as member names, never a hash id.
    assert "hasTelemetry" in page_a
    assert "Alert, Log, Metric, Trace" in page_a
    assert "RuntimePlatform, Server" in page_a
