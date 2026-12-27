#!/usr/bin/env bash
# Line budget shared by CI and `loopzero check`. Caps are absolute. A budget over
# its cap fails only if it also grew against its base, so a repository that is
# already over can still merge changes that hold or shrink and never deadlocks.
# Function complexity is Ruff's C901 rule (pyproject.toml).
# Usage: scripts/size_budget.sh [BASE]   (default: merge-base with origin/main)
set -euo pipefail
# Each run prints current totals and headroom against these caps.
SRC_CAP=8281
ROUTER_CAP=554
ROUTER_TESTS_CAP=455
ROUTER_LISTENER_CAP=200
ROUTER_LISTENER_TESTS_CAP=180
WORKFLOW_HEALTH_CAP=800
WORKFLOW_HEALTH_TESTS_CAP=397
STAFFING_CAP=310
STAFFING_TESTS_CAP=175
WAIT_REGISTER_CAP=320
WAIT_REGISTER_TESTS_CAP=230
CODE_HEALTH_CAP=330
CODE_HEALTH_TESTS_CAP=200
TESTS_CAP=13828
CORE_DOCS_CAP=1500
DELEGATION_DOC_CAP=660
base=${1:-$(git merge-base HEAD origin/main)}
count_base() {
  local path=$1 ext=$2 exclude=$3 row metadata
  # Only send object IDs, so tabs and newlines in filenames never enter the batch.
  git -c core.quotepath=off ls-tree -rz "$base" -- "$path" \
    | while IFS= read -r -d '' row; do
        if [[ $row == 100* && $row =~ $ext && ! $row =~ $exclude ]]; then
          metadata=${row%%$'\t'*}
          printf '%s\n' "${metadata##* }"
        fi
      done \
    | git cat-file --batch='%(objectsize)' \
    | LC_ALL=C awk '
        # A decimal byte count, then exactly that many bytes and one extra LF.
        !left {
          if ($0 !~ /^[0-9]+$/) exit 1
          left = $0 + 1
          next
        }
        {
          left -= length($0) + 1
          if (left < 0) exit 1
          if (left || length($0)) total++
        }
        END { if (left) exit 1; print total + 0 }
      '
}
# The candidate is the working tree, so uncommitted and new files count too.
count_tree() {
  local path=$1 ext=$2 exclude=$3 file
  git -c core.quotepath=off ls-files -zco --exclude-standard -- "$path" | { grep -z "$ext" | grep -zv "$exclude" || true; } \
    | while IFS= read -r -d '' file; do
        if [ -f "$file" ] && [ ! -L "$file" ]; then printf './%s\0' "$file"; fi
      done \
    | xargs -0 -r awk 'END {print NR}' | awk '{total += $1} END {print total + 0}'
}
status=0
report() { # name path cap ext_re
  local now was exclude=${5:-^$}
  now=$(count_tree "$2" "$4" "$exclude"); was=$(count_base "$2" "$4" "$exclude")
  echo "$1=$now (base $was, delta $((now - was)), cap $3, headroom $(($3 - now)))"
  if [ "$now" -gt "$3" ] && [ "$now" -gt "$was" ]; then status=1; fi
}
report src src/loopzero "$SRC_CAP" '\.py$'
report runner_router integrations/runner-router/src "$ROUTER_CAP" '\.py$' '/listener/'
report runner_router_tests integrations/runner-router/tests "$ROUTER_TESTS_CAP" '\.py$' '/tests/listener/'
report runner_router_listener integrations/runner-router/src/loopzero_runner_router/listener "$ROUTER_LISTENER_CAP" '\.py$'
report runner_router_listener_tests integrations/runner-router/tests/listener "$ROUTER_LISTENER_TESTS_CAP" '\.py$'
report workflow_health integrations/workflow-health/src "$WORKFLOW_HEALTH_CAP" '\.py$'
report workflow_health_tests integrations/workflow-health/tests "$WORKFLOW_HEALTH_TESTS_CAP" '\.py$'
report staffing integrations/staffing/src "$STAFFING_CAP" '\.py$'
report staffing_tests integrations/staffing/tests "$STAFFING_TESTS_CAP" '\.py$'
report wait_register integrations/wait-register/src "$WAIT_REGISTER_CAP" '\.py$'
report wait_register_tests integrations/wait-register/tests "$WAIT_REGISTER_TESTS_CAP" '\.py$'
report code_health integrations/code-health/src "$CODE_HEALTH_CAP" '\.py$'
report code_health_tests integrations/code-health/tests "$CODE_HEALTH_TESTS_CAP" '\.py$'
report tests tests "$TESTS_CAP" '\.py$'
report core_docs core "$CORE_DOCS_CAP" '\.md$'
report delegation_doc docs/DELEGATION.md "$DELEGATION_DOC_CAP" '\.md$'

[ "$status" -eq 0 ] || echo "size budget: FAIL (over cap and grew against base)"
exit "$status"
