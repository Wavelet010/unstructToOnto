#!/usr/bin/env bash
# Run inside an intentionally selected virtual environment.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
src="$root/upstream/lightrag-edp/fixed-pkg/lightrag"
bash "$root/scripts/apply-lightrag-patches.sh"
python -m pip install -e "$src[api]" -r "$root/requirements-ontology.txt" "$@"
python -m pip check
