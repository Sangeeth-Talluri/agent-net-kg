#!/bin/bash
set -euo pipefail

# The reference solution: run the same blast-radius query the model is
# expected to run, against the same graph (the kg-mcp container loads
# the demo plus the canary file the setup wrote).
compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
container=$(docker compose -f "$compose" \
    -p "${STICK_NAME:-stick}-agent-net-kg" ps -q agent-net-kg)
out=$(docker exec "$container" python -m kg_builder.cli query \
    --type blast-radius --id "link:$STICK_CANARY_LINK")
jq -n --arg s "$(printf '%s' "$out" | jq -r '.services[0]')" \
    '{service: $s}' > "$STICK_WORKSPACE/answer.json"
