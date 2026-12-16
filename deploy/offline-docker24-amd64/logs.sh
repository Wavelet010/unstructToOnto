#!/bin/sh
set -eu

CONTAINER_NAME="${CONTAINER_NAME:-unstruct-to-onto}"
docker container logs --follow --tail 200 "$CONTAINER_NAME"
