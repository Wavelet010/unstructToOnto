#!/usr/bin/env bash
# Executed from the transferred bundle, no repository or network install needed.
set -euo pipefail
cd "$(dirname "$0")"
sha256sum -c SHA256SUMS
[[ -f .env ]] || { echo "Copy .env.example to .env and configure real model endpoints first." >&2; exit 1; }
docker compose version >/dev/null
image="$(docker compose -f compose.yaml config --images)"
[[ "$image" == unstruct-to-onto:* && "$image" != *$'\n'* ]] || { echo "Unexpected compose image" >&2; exit 1; }
case "$(docker info --format '{{.Architecture}}')" in
    x86_64|amd64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) echo "Unsupported Docker architecture" >&2; exit 1 ;;
esac
[[ "$image" == *-"$arch" ]] || { echo "Bundle architecture mismatch" >&2; exit 1; }
docker load -i image.tar
[[ "$(docker image inspect "$image" --format '{{.Os}}/{{.Architecture}}')" == "linux/$arch" ]]
[[ "$(docker image inspect "$image" --format '{{.Id}}')" == "$(cat image-id.txt)" ]]
mkdir -p data/rag_storage data/inputs data/prompts
docker compose -f compose.yaml up -d --no-build --pull never
docker compose -f compose.yaml ps
