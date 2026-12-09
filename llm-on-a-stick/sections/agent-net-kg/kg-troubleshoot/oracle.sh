#!/bin/bash
set -euo pipefail

compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
container=$(docker compose -f "$compose" \
    -p "${STICK_NAME:-stick}-agent-net-kg" ps -q agent-net-kg)
out=$(docker exec "$container" python -m kg_builder.cli query \
    --type verify --id "link:$STICK_CANARY_LINK" \
    --target "link:$STICK_CANARY_TARGET")
failed=$(printf '%s' "$out" | jq -c '[.checks[] | select(.ok == false) | .name]')
jq -n --arg f "link:$STICK_CANARY_LINK" \
    --arg t "link:$STICK_CANARY_TARGET" --argjson fc "$failed" \
    '{failing: $f, target: $t, failed_checks: $fc}' \
    > "$STICK_WORKSPACE/answer.json"
