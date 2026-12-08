#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
bash "$root/scripts/apply-lightrag-patches.sh"
export PYTHONPATH="$root:$root/upstream/lightrag-edp/fixed-pkg/lightrag${PYTHONPATH:+:$PYTHONPATH}"
exec python -m lightrag.api.lightrag_server "$@"
