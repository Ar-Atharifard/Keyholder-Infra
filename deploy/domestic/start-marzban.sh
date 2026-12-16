#!/usr/bin/env bash
set -euo pipefail

project=${1:?Compose project required}
shift
export COMPOSE_REMOVE_ORPHANS=false
compose=(docker compose --project-name "$project" "$@")

"${compose[@]}" config --format json | python3 -c '
import json, sys
service = json.load(sys.stdin)["services"]["marzban"]
if service.get("depends_on"):
    sys.exit("Review Marzban dependencies before recreating the service")
'
"${compose[@]}" create --force-recreate --no-build --pull never marzban
container=$("${compose[@]}" ps --all --quiet marzban)
if [[ ! $container =~ ^[0-9a-f]{12,64}$ ]]; then
    echo "Expected exactly one Marzban container after creation" >&2
    exit 1
fi

docker start "$container"
[[ $(docker inspect --format '{{.State.Running}}' "$container") == true ]]
