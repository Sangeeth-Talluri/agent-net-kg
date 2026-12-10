"""llm-on-a-stick entry tests: the task section is format-correct.

The task.yaml files are validated against the framework's own schema
(when llm_on_a_stick is installed; skipped otherwise). The section
name is not in the framework's enum yet -- adding a section means
adding it to task.schema.json upstream -- so the schema check runs
with the enum extended to include "agent-net-kg", which is exactly
the upstream change. The service/script/shell files are checked
structurally either way.
"""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent / "llm-on-a-stick"
SECTION = ROOT / "sections" / "agent-net-kg"


def test_tasks_validate_against_framework_schema():
    llm = pytest.importorskip("llm_on_a_stick")
    schema_path = Path(llm.__file__).parent / "data" / "task.schema.json"
    schema = json.loads(schema_path.read_text())
    schema["properties"]["section"]["enum"].append("agent-net-kg")
    tasks = sorted(SECTION.glob("*/task.yaml"))
    assert len(tasks) == 4
    for task_file in tasks:
        task = yaml.safe_load(task_file.read_text())
        import jsonschema

        jsonschema.validate(task, schema)


def test_tasks_are_four_tiers_with_one_floor():
    tiers = {}
    floors = []
    for task_file in sorted(SECTION.glob("*/task.yaml")):
        task = yaml.safe_load(task_file.read_text())
        tiers[task["id"]] = task["tier"]
        if task.get("floor"):
            floors.append(task["id"])
    assert tiers == {
        "kg-blast-radius": "basic",
        "kg-bridge-path": "intermediate",
        "kg-spof": "advanced",
        "kg-troubleshoot": "expert",
    }
    assert floors == ["kg-blast-radius"]


def test_service_and_scripts_are_well_formed():
    service = yaml.safe_load(
        (ROOT / "services" / "agent-net-kg" / "service.yaml").read_text())
    assert service["name"] == "agent-net-kg"
    assert service["mcp"]["server"] == "agent-net-kg"
    assert service["mcp"]["version"] == "0.3.2"
    assert set(service["mcp"]["allow"]) == {
        "blast_radius", "bridge_path", "bgp_flaps", "spof",
        "what_changed", "troubleshoot", "verify_failover"}
    for script in sorted(SECTION.glob("*/script.yaml")):
        data = yaml.safe_load(script.read_text())
        assert data["steps"], script
        assert all("tool" in s for s in data["steps"]), script
        assert data["steps"][-1]["tool"] == "submit_answer", script
    for shell in sorted(SECTION.glob("*/setup.sh")) + sorted(
            SECTION.glob("*/oracle.sh")):
        result = subprocess.run(["bash", "-n", str(shell)], check=False,
                                capture_output=True, text=True)
        assert result.returncode == 0, (shell, result.stderr)
        assert shell.stat().st_mode & 0o111, shell
