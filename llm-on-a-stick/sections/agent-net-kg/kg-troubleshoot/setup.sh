#!/bin/bash

# One degraded link and one healthy interconnect to fail over to, plus
# a degraded interconnect as a distractor, so the verdict has to come
# from the graph. The target is healthy by construction, so the
# failover is safe and no check fails. See kg-blast-radius/setup.sh
# for how the file reaches the kg-mcp container.
set -euo pipefail

cat > "$STICK_WORKSPACE/topology.json" <<EOF
{
  "nodes": [
    {"id": "link:${STICK_CANARY_LINK}", "label": "Link",
     "props": {"circuitId": "CANARY-1", "status": "degraded"}},
    {"id": "link:${STICK_CANARY_TARGET}", "label": "CloudInterconnect",
     "labels": ["Link"],
     "props": {"circuitId": "CANARY-2", "status": "up"}},
    {"id": "link:other-target", "label": "CloudInterconnect",
     "labels": ["Link"],
     "props": {"circuitId": "OTHER-2", "status": "degraded"}}
  ],
  "rels": []
}
EOF

compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
docker compose -f "$compose" -p "${STICK_NAME:-stick}-agent-net-kg" \
    restart agent-net-kg || true
