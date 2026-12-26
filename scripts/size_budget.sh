#!/usr/bin/env bash
# Keep the same entry point for CI, local checks and standalone comparisons.
set -euo pipefail
exec uv run --offline --no-project --python 3.14 python "$(dirname "$0")/size_budget.py" "$@"
