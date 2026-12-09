#!/bin/bash

# One site with exactly one WAN circuit (a single point of failure) and
# one redundant site with two circuits, so the count has to come from
# the graph. See kg-blast-radius/setup.sh for how the file reaches the
# kg-mcp container.
set -euo pipefail

cat > "$STICK_WORKSPACE/topology.json" <<EOF
{
  "nodes": [
    {"id": "site:${STICK_CANARY_SITE}", "label": "BranchOffice",
     "labels": ["Site"]},
    {"id": "link:canary-uplink", "label": "Link",
     "props": {"circuitId": "CANARY-1", "status": "up"}},
    {"id": "site:redundant", "label": "BranchOffice", "labels": ["Site"]},
    {"id": "link:redundant-a", "label": "Link",
     "props": {"circuitId": "RED-A", "status": "up"}},
    {"id": "link:redundant-b", "label": "Link",
     "props": {"circuitId": "RED-B", "status": "up"}}
  ],
  "rels": [
    {"type": "USES_CIRCUIT", "start": "site:${STICK_CANARY_SITE}",
     "end": "link:canary-uplink"},
    {"type": "USES_CIRCUIT", "start": "site:redundant",
     "end": "link:redundant-a"},
    {"type": "USES_CIRCUIT", "start": "site:redundant",
     "end": "link:redundant-b"}
  ]
}
EOF

compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
docker compose -f "$compose" -p "${STICK_NAME:-stick}-agent-net-kg" \
    restart agent-net-kg || true
