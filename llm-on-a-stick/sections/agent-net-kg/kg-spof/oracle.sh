#!/bin/bash
set -euo pipefail

compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
container=$(docker compose -f "$compose" \
    -p "${STICK_NAME:-stick}-agent-net-kg" ps -q agent-net-kg)
out=$(docker exec "$container" python -m kg_builder.cli query --type spof)
count=$(printf '%s' "$out" | jq -r \
    --arg s "site:$STICK_CANARY_SITE" '.[] | select(.site == $s) | .circuits')
jq -n --arg s "site:$STICK_CANARY_SITE" --argjson c "$count" \
    '{site: $s, circuits: $c}' > "$STICK_WORKSPACE/answer.json"
