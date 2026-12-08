#!/usr/bin/env bash
# Run on a network-enabled build machine with the SAME architecture as target.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
if [[ $# != 1 ]]; then echo "Usage: bash scripts/build-offline.sh NEW_OUTPUT_DIRECTORY" >&2; exit 2; fi
for tool in docker git python3 tar sha256sum; do command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }; done
docker compose version >/dev/null
case "$(docker info --format '{{.Architecture}}')" in
    x86_64|amd64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) echo "Unsupported Docker architecture" >&2; exit 1 ;;
esac
out="$(python3 -c 'import pathlib,sys;print(pathlib.Path(sys.argv[1]).resolve())' "$1")"
[[ ! -e "$out" ]] || { echo "Output already exists: $out" >&2; exit 1; }
mkdir -p "$(dirname "$out")"
scratch="$(mktemp -d "$(dirname "$out")/.unstruct-build.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
python3 "$root/scripts/stage-offline.py" "$scratch/stage" --arch "$arch"
stage="$scratch/stage"
bundle="$stage/bundle"
image="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["image"])' "$bundle/build-info.json")"
base="unstruct-native:${image#*:}"
src="$stage/native/fixed-pkg/lightrag"
DOCKER_BUILDKIT=1 docker build --platform "linux/$arch" -f "$src/docker/Dockerfile" -t "$base" "$src"
DOCKER_BUILDKIT=1 docker build --platform "linux/$arch" --build-arg "BASE_IMAGE=$base" -f "$stage/overlay/Dockerfile.ontology" -t "$image" "$stage/overlay"
# Check the actual image without networking, using the upstream service UID.
docker run --rm --network none --user 1000:1000 --entrypoint /app/.venv/bin/python "$image" /app/ontology-smoke/check-offline-image.py | tee "$bundle/image-check.log"
docker run --rm --network none --user 1000:1000 --entrypoint /app/.venv/bin/python "$image" -m pip list --format=freeze > "$bundle/python-versions.txt"
docker image inspect "$image" --format '{{.Id}}' > "$bundle/image-id.txt"
docker save -o "$bundle/image.tar" "$image"
# Validate real compose syntax with an ephemeral nonsecret configuration.
cp "$bundle/.env.example" "$bundle/.env"
(cd "$bundle" && docker compose -f compose.yaml config --images | grep -Fx "$image")
rm "$bundle/.env"
chmod +x "$bundle/deploy-offline.sh"
(cd "$bundle" && sha256sum image.tar image-id.txt compose.yaml build-info.json .env.example deploy-offline.sh README-offline.md image-check.log python-versions.txt > SHA256SUMS)
# Do not replace an existing deployment or partially publish a failed build.
[[ ! -e "$out" ]] || { echo "Output appeared during build: $out" >&2; exit 1; }
mv -T --no-clobber "$bundle" "$out"
[[ ! -e "$bundle" ]] || { echo "Output appeared during build" >&2; exit 1; }
echo "Offline bundle: $out"
