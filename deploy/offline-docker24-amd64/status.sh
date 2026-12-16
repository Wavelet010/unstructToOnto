#!/bin/sh
set -eu

CONTAINER_NAME="${CONTAINER_NAME:-unstruct-to-onto}"

if ! docker container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
    echo "Container '$CONTAINER_NAME' does not exist."
    exit 1
fi

docker container inspect --format \
    'name={{.Name}} status={{.State.Status}} running={{.State.Running}} image={{.Config.Image}} started={{.State.StartedAt}}' \
    "$CONTAINER_NAME"
docker container logs --tail 40 "$CONTAINER_NAME"
