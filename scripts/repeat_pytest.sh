#!/usr/bin/env bash
# Run a pytest selection N times through `make pytest` (workspace rule: a timing-sensitive test runs ~20x in the
# evidence before it is called green). Every run's status and duration is printed; `repeat_pytest: passed (N runs)` is
# printed only when every run exited 0.
# Usage: bash scripts/repeat_pytest.sh N PYTEST_ARGS...
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
runs=${1:?usage: repeat_pytest.sh N PYTEST_ARGS...}
shift
[ "$#" -gt 0 ] || { echo "usage: repeat_pytest.sh N PYTEST_ARGS..." >&2; exit 2; }
failed=0
for i in $(seq "$runs"); do
  started=$(date +%s)
  set +e
  ( set -e; make pytest ARGS="$*" ) > /dev/null 2>&1
  status=$?
  set -e
  echo "run $i/$runs: exit $status in $(( $(date +%s) - started ))s"
  [ "$status" -eq 0 ] || failed=$((failed + 1))
done
[ "$failed" -eq 0 ] || { echo "repeat_pytest: $failed of $runs runs failed" >&2; exit 1; }
echo "repeat_pytest: passed ($runs runs)"
