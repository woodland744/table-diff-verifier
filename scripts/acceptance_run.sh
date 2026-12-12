#!/usr/bin/env bash
# The full acceptance set of a milestone (workspace rule "Verification tiers"), run once in a fresh clone of the accepted
# commit: make ci, the M3, M2 and M1 controls, one verbose pytest run of tests/ without tests/infra, the tested-size bench
# (key indexed and not), and 20 runs each of the timing-sensitive set, the unforced race, the five deadline tests and the
# M3 command tests. Every step runs whatever an earlier one did; the summary has one line per step, "STEP EXIT FINISHED",
# and this script exits 1 when any step did not exit 0. Each step's console output is OUT/PREFIX-STEP.log; the runners' own
# full logs stay in the clone's docs/evidence/raw/ (the caller copies them, by name, into the evidence).
# Usage: bash scripts/acceptance_run.sh OUT PREFIX     (from the clone's root; OUT must not exist)
set -euo pipefail
shopt -s inherit_errexit

out=${1:?usage: acceptance_run.sh OUT PREFIX}
prefix=${2:?usage: acceptance_run.sh OUT PREFIX}
[ ! -e "$out" ] || { echo "acceptance_run: $out exists" >&2; exit 2; }
export UID GID="${GID:-$(id -g)}"
cd "$(dirname "$0")/.."
mkdir -p "$out"
summary="$out/$prefix-run-summary.txt"
failed=0

step() {  # step NAME COMMAND...
  local name=$1 rc
  shift
  set +e
  ( set -e; "$@" ) > "$out/$prefix-$name.log" 2>&1
  rc=$?
  set -e
  echo "$name $rc $(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$summary"
  [ "$rc" -eq 0 ] || failed=$((failed + 1))
}

TIMING="tests/test_consistency.py tests/test_closure.py tests/test_trust.py tests/test_compare.py tests/test_types.py tests/test_nodes.py tests/test_shapes.py"
RACE="tests/test_trust.py::test_the_unforced_race_never_reports_identical_and_complete_for_relations_that_differ_in_every_committed_state"
DEADLINE="tests/test_compare.py::test_ae6_a_comparison_over_its_time_limit_is_incomplete_with_the_time_out_reason_and_no_final_counts \
tests/test_compare.py::test_the_deadline_is_for_the_whole_run_not_for_each_statement \
tests/test_compare.py::test_a_statement_that_is_still_running_when_the_deadline_comes_is_cancelled \
tests/test_consistency.py::test_a_lock_that_is_not_released_before_the_deadline_is_a_time_out_not_an_error_and_never_identical \
tests/test_shapes.py::test_examples_cancelled_by_the_server_keep_the_counts_that_prove_a_difference"
CLI="tests/test_cli.py tests/test_cli_adversarial.py tests/test_canary.py tests/test_report.py"

step make-ci make ci
step controls-m3 make controls M=m3
step controls-m2 make controls M=m2
step controls-m1 make controls M=m1
step verbose make test PYTEST_ARGS="-v -rA --ignore=tests/infra tests"
step bench-indexed make py ARGS="scripts/bench.py"
step bench-no-index make py ARGS="scripts/bench.py --no-index"
mkdir -p "$out/$prefix-repeat-runs"
for set in timing:"$TIMING" race:"$RACE" deadline:"$DEADLINE" cli:"$CLI"; do
  name=${set%%:*}
  selection=${set#*:}
  mark=$(mktemp)
  # shellcheck disable=SC2086
  step "repeat-$name" bash scripts/repeat_pytest.sh 20 $selection
  find docs/evidence/raw -maxdepth 1 -name 'pytest-*.log' -newer "$mark" -exec cp -t "$out/$prefix-repeat-runs" {} +
  mkdir -p "$out/$prefix-repeat-runs/$name"
  mv "$out/$prefix-repeat-runs"/pytest-*.log "$out/$prefix-repeat-runs/$name/"
  rm -f "$mark"
done
echo "acceptance_run: $failed step(s) failed" >> "$summary"
[ "$failed" -eq 0 ]
