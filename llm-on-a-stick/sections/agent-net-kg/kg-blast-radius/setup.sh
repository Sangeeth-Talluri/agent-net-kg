#!/bin/bash

# One degraded link, one service that depends on it (through an API and
# a router), and one distractor service on a healthy link, so the answer
# has to come from the graph, not from a guess. The file is mounted at
# /canary in the kg-mcp container (see services/agent-net-kg/compose.yaml);
# the server loads it at startup, so restart it after writing.
set -euo pipefail

cat > "$STICK_WORKSPACE/topology.json" <<EOF
{
  "nodes": [
    {"id": "site:canary", "label": "BranchOffice", "labels": ["Site"]},
    {"id": "link:${STICK_CANARY_LINK}", "label": "Link",
     "props": {"circuitId": "CANARY-1", "status": "degraded"}},
    {"id": "device:canary-rtr", "label": "EdgeRouter",
     "labels": ["Router", "NetworkDevice"],
     "props": {"hostname": "canary-rtr", "status": "up"}},
    {"id": "app:canary-api", "label": "APIService",
     "labels": ["BusinessApplication"]},
    {"id": "svc:${STICK_CANARY_SERVICE}", "label": "BusinessService",
     "props": {"name": "${STICK_CANARY_SERVICE}"}},
    {"id": "link:other", "label": "Link",
     "props": {"circuitId": "OTHER-1", "status": "up"}},
    {"id": "device:other-rtr", "label": "EdgeRouter",
     "labels": ["Router", "NetworkDevice"],
     "props": {"hostname": "other-rtr", "status": "up"}},
    {"id": "app:other-api", "label": "APIService",
     "labels": ["BusinessApplication"]},
    {"id": "svc:other", "label": "BusinessService",
     "props": {"name": "Other Service"}}
  ],
  "rels": [
    {"type": "USES_CIRCUIT", "start": "site:canary",
     "end": "link:${STICK_CANARY_LINK}"},
    {"type": "LOCATED_AT", "start": "device:canary-rtr",
     "end": "site:canary"},
    {"type": "DEPENDS_ON", "start": "device:canary-rtr",
     "end": "link:${STICK_CANARY_LINK}"},
    {"type": "DEPENDS_ON", "start": "app:canary-api",
     "end": "device:canary-rtr"},
    {"type": "DEPENDS_ON", "start": "svc:${STICK_CANARY_SERVICE}",
     "end": "app:canary-api"},
    {"type": "USES_CIRCUIT", "start": "site:canary", "end": "link:other"},
    {"type": "DEPENDS_ON", "start": "device:other-rtr",
     "end": "link:other"},
    {"type": "DEPENDS_ON", "start": "app:other-api",
     "end": "device:other-rtr"},
    {"type": "DEPENDS_ON", "start": "svc:other", "end": "app:other-api"}
  ]
}
EOF

# The server may not be running yet (it starts per attempt); restart is
# a no-op then, and the fresh start loads the file. Ignore the failure.
compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
docker compose -f "$compose" -p "${STICK_NAME:-stick}-agent-net-kg" \
    restart agent-net-kg || true
