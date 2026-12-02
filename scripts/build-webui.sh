#!/usr/bin/env bash
# Build the actual pinned LightRAG UI, not a substitute bundle.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--skip-install" ) ]]; then
    echo "Usage: bash scripts/build-webui.sh [--skip-install]" >&2
    exit 2
fi
command -v bun >/dev/null || { echo "Install Bun in the build environment first" >&2; exit 1; }
bash "$root/scripts/apply-lightrag-patches.sh"
src="$root/upstream/lightrag-edp/fixed-pkg/lightrag"
cd "$src/lightrag_webui"
[[ -f bun.lock ]] || { echo "Pinned Bun lockfile missing" >&2; exit 1; }
if [[ "${1:-}" != "--skip-install" ]]; then
    bun install --frozen-lockfile
fi
# Vite alone transpiles TypeScript without checking it.
bun run tsc --noEmit
bun run build
test -s "$src/lightrag/api/webui/index.html"
test -d "$src/lightrag/api/webui/assets"
echo "Pinned LightRAG WebUI type check and build completed"
