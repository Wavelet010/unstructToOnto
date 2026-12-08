#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
src="$root/upstream/lightrag-edp"
pin=47f67ae9dd9c20542e4fb772cf8779b953c25c3a
if [[ ! -f "$src/fixed-pkg/lightrag/lightrag/api/lightrag_server.py" ]] || [[ "$(git -C "$src" rev-parse HEAD)" != "$pin" ]]; then
    echo "Initialize pinned LightRAG submodule first: git submodule update --init --recursive" >&2
    exit 1
fi
exec python "$root/scripts/apply-lightrag-patches.py" "$src" "$pin" "$root"/patches/*.patch
