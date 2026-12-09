"""MCP Registry entry tests: server.json is well-formed and in sync.

The full schema check runs locally against the official schema URL
(see docs/mcp-registry.md); this test asserts the invariants that
must hold without a network fetch: the name, the description limit,
the version matching the package, and the PyPI package entry.
"""

import json
import re
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent.parent


def test_server_json_is_in_sync():
    server = json.loads((ROOT / "server.json").read_text())
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+",
                        server["name"])
    assert server["name"] == "io.github.Sangeeth-Talluri/agent-net-kg"
    assert len(server["description"]) <= 100
    assert server["version"] == pyproject["project"]["version"]
    assert server["repository"]["source"] == "github"
    assert server["repository"]["url"] == (
        "https://github.com/Sangeeth-Talluri/agent-net-kg")
    packages = server["packages"]
    assert len(packages) == 1
    package = packages[0]
    assert package["registryType"] == "pypi"
    assert package["identifier"] == "agent-net-kg"
    assert package["version"] == pyproject["project"]["version"]
    assert package["transport"] == {"type": "stdio"}
    assert package["runtimeHint"] == "uvx"
    env_names = {v["name"]
                 for v in package["environmentVariables"]}
    assert env_names == {"KG_BACKEND", "KG_CONNECTORS"}
    readme = (ROOT / "README.md").read_text()
    assert "mcp-name: io.github.Sangeeth-Talluri/agent-net-kg" in readme
