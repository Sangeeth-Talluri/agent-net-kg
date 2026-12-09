#!/bin/bash

# One dependency between two APIs, with a network path of exactly one
# device and one link, plus a distractor dependency on a different path,
# so the answer has to come from the graph. See kg-blast-radius/setup.sh
# for how the file reaches the kg-mcp container.
set -euo pipefail

cat > "$STICK_WORKSPACE/topology.json" <<EOF
{
  "nodes": [
    {"id": "app:canary-api-a", "label": "APIService",
     "labels": ["BusinessApplication"]},
    {"id": "app:canary-api-b", "label": "APIService",
     "labels": ["BusinessApplication"]},
    {"id": "dep:${STICK_CANARY_DEP}", "label": "ServiceDependency"},
    {"id": "path:${STICK_CANARY_DEP}", "label": "NetworkPath"},
    {"id": "device:canary-rtr", "label": "EdgeRouter",
     "labels": ["Router", "NetworkDevice"],
     "props": {"hostname": "canary-rtr", "status": "up"}},
    {"id": "link:canary-link", "label": "Link",
     "props": {"circuitId": "CANARY-1", "status": "degraded"}},
    {"id": "app:other-a", "label": "APIService",
     "labels": ["BusinessApplication"]},
    {"id": "app:other-b", "label": "APIService",
     "labels": ["BusinessApplication"]},
    {"id": "dep:other", "label": "ServiceDependency"},
    {"id": "path:other", "label": "NetworkPath"},
    {"id": "device:other-rtr", "label": "EdgeRouter",
     "labels": ["Router", "NetworkDevice"],
     "props": {"hostname": "other-rtr", "status": "up"}},
    {"id": "link:other", "label": "Link",
     "props": {"circuitId": "OTHER-1", "status": "up"}}
  ],
  "rels": [
    {"type": "FROM_SERVICE", "start": "dep:${STICK_CANARY_DEP}",
     "end": "app:canary-api-a"},
    {"type": "TO_SERVICE", "start": "dep:${STICK_CANARY_DEP}",
     "end": "app:canary-api-b"},
    {"type": "HAS_NETWORK_PATH", "start": "dep:${STICK_CANARY_DEP}",
     "end": "path:${STICK_CANARY_DEP}"},
    {"type": "CARRIES_TRAFFIC_FOR", "start": "path:${STICK_CANARY_DEP}",
     "end": "dep:${STICK_CANARY_DEP}"},
    {"type": "CONSISTS_OF", "start": "path:${STICK_CANARY_DEP}",
     "end": "device:canary-rtr"},
    {"type": "CONSISTS_OF", "start": "path:${STICK_CANARY_DEP}",
     "end": "link:canary-link"},
    {"type": "FROM_SERVICE", "start": "dep:other", "end": "app:other-a"},
    {"type": "TO_SERVICE", "start": "dep:other", "end": "app:other-b"},
    {"type": "HAS_NETWORK_PATH", "start": "dep:other", "end": "path:other"},
    {"type": "CARRIES_TRAFFIC_FOR", "start": "path:other",
     "end": "dep:other"},
    {"type": "CONSISTS_OF", "start": "path:other",
     "end": "device:other-rtr"},
    {"type": "CONSISTS_OF", "start": "path:other", "end": "link:other"}
  ]
}
EOF

compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
docker compose -f "$compose" -p "${STICK_NAME:-stick}-agent-net-kg" \
    restart agent-net-kg || true
