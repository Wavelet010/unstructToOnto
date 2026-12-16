#!/bin/sh
set -eu

CONTAINER_NAME="${CONTAINER_NAME:-unstruct-to-onto}"

if ! docker container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
    echo "Container '$CONTAINER_NAME' does not exist."
    exit 0
fi

docker container rm --force "$CONTAINER_NAME" >/dev/null
echo "Container '$CONTAINER_NAME' was removed. Persistent data was kept."
