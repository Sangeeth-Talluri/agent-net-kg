#!/bin/bash
set -euo pipefail

compose="$(dirname "$0")/../../../services/agent-net-kg/compose.yaml"
container=$(docker compose -f "$compose" \
    -p "${STICK_NAME:-stick}-agent-net-kg" ps -q agent-net-kg)
out=$(docker exec "$container" python -m kg_builder.cli query \
    --type bridge --id "dep:$STICK_CANARY_DEP")
device=$(printf '%s' "$out" | jq -r \
    '.[] | select(.element | startswith("device:")) | .element')
link=$(printf '%s' "$out" | jq -r \
    '.[] | select(.element | startswith("link:")) | .element')
jq -n --arg d "$device" --arg l "$link" \
    '{device: $d, link: $l}' > "$STICK_WORKSPACE/answer.json"
