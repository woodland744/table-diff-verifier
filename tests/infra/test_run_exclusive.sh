#!/usr/bin/env bash
# Host-side test for scripts/run_exclusive.sh (needs the Docker CLI, so it cannot run in dev).
# Starts its own holder containers and lock holder, and removes only those (by the IDs it got).
set -euo pipefail
# Command substitutions keep set -e; a function called from if, &&, || or ! does not, so such
# calls go through ( set -e; ... ) with the status read outside the condition.
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$repo"
export UID GID="${GID:-$(id -g)}"
fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "ok: $*"; }
holders=()
image=$(sed -n 's/^FROM \(python[^ ]*@sha256:[0-9a-f]\{64\}\) AS base$/\1/p' Dockerfile)
[ -n "$image" ] || { echo "FAIL: no pinned base image in the Dockerfile" >&2; exit 1; }
# A private lock file, so the wrapper under test takes a lock of its own even when
# make test-host runs this script under an outer run_exclusive.sh.
mkdir -p "$repo/docs/evidence/raw"
lockdir=$(mktemp -d "$repo/docs/evidence/raw/exclusive-selftest.XXXXXX")
lock="$lockdir/lock"
# flock -o keeps the lock in the flock process only, so killing it releases the lock.
release_lock() {
  [ -n "${lock_pid:-}" ] || return 0
  pkill -P "$lock_pid" 2> /dev/null || true
  kill "$lock_pid" 2> /dev/null || true
  wait "$lock_pid" 2> /dev/null || true
  lock_pid=
}
remove_holders() {
  [ ${#holders[@]} -eq 0 ] || docker rm -f "${holders[@]}" > /dev/null
  holders=()
}
cleanup() {
  remove_holders
  release_lock
  rm -f "$lock" && rmdir "$lockdir"
}
trap cleanup EXIT
wrapper() { env -u RUN_EXCLUSIVE_HOLDER RUN_EXCLUSIVE_LOCK="$lock" bash scripts/run_exclusive.sh "$@"; }
expect_refusal() {  # expected-status expected-message [--starts "SERVICES"]
  local want=$1 text=$2
  shift 2
  set +e
  msg=$(wrapper "$@" exclusive-selftest -- echo should-not-run 2>&1)
  status=$?
  set -e
  [ "$status" -eq "$want" ] || fail "expected exit $want, got $status: $msg"
  case "$msg" in *"$text"*) ;; *) fail "expected '$text' in: $msg" ;; esac
  case "$msg" in *should-not-run*) fail "the command ran: $msg" ;; esac
}
holder() {  # holder DOCKER_RUN_LIMIT_ARGS...: a labelled container of this repo that only sleeps
  holders+=("$(docker run -d --rm "$@" --label jobs.team=dc --label jobs.repo=table-diff-verifier \
    --label jobs.run=exclusive-selftest --user "$UID:$GID" "$image" sleep 120)")
}

[ -z "$(docker ps -q --filter label=jobs.team=dc)" ] || fail "other dc containers are running; this test needs an idle track"

# 1. With nothing else running, the command runs and its output lands in a log file.
out=$(wrapper exclusive-selftest -- echo hello-from-runner) || fail "free run exited $?"
log=$(printf '%s\n' "$out" | sed -n 's/^log: //p')
[ -f "$log" ] || fail "no log file reported: $out"
grep -qx hello-from-runner "$log" || fail "log $log lacks the command output"
case "$out" in *"budget: 1.00 CPUs and 1280 MiB with the start"*) ;; *) fail "unexpected budget line: $out" ;; esac
pass "a free run logs its output and counts dev's limits"

# 2. A failing command's exit status is passed through.
set +e
wrapper exclusive-selftest -- sh -c 'exit 7' > /dev/null
status=$?
set -e
[ "$status" -eq 7 ] || fail "expected exit 7 from the wrapped command, got $status"
pass "the command's exit status is passed through"

# 3. While another process holds the lock, the wrapper refuses before checking anything else.
flock -o "$lock" sleep 60 &
lock_pid=$!
for _ in $(seq 50); do
  flock -n "$lock" true 2> /dev/null || break
  sleep 0.1
done
expect_refusal 3 "another runner holds the lock"
# RUN_EXCLUSIVE_HOLDER alone does not skip the lock: fd 9 must really be the lock file.
set +e
msg=$(RUN_EXCLUSIVE_HOLDER=forged RUN_EXCLUSIVE_LOCK="$lock" \
  bash scripts/run_exclusive.sh exclusive-selftest -- echo should-not-run 2>&1 9>&-)
status=$?
set -e
[ "$status" -eq 3 ] || fail "a forged RUN_EXCLUSIVE_HOLDER skipped the lock: exit $status: $msg"
# Even with fd 9 open on the lock file, a description that does not hold the lock cannot skip it.
set +e
msg=$(RUN_EXCLUSIVE_HOLDER=forged RUN_EXCLUSIVE_LOCK="$lock" \
  bash scripts/run_exclusive.sh exclusive-selftest -- echo should-not-run 2>&1 9>"$lock")
status=$?
set -e
[ "$status" -eq 3 ] || fail "fd 9 on the lock file without holding it skipped the lock: exit $status: $msg"
release_lock
pass "a held lock refuses (exit 3), and a forged holder cannot skip it"

# 3b. A genuine nested call runs under the outer lock instead of refusing.
out=$(wrapper exclusive-selftest -- env RUN_EXCLUSIVE_LOCK="$lock" \
  bash scripts/run_exclusive.sh exclusive-selftest-inner -- echo nested-ran) || fail "nested run exited $?: $out"
outer_log=$(printf '%s\n' "$out" | sed -n 's/^log: //p' | tail -n 1)
inner_log=$(sed -n 's/^log: //p' "$outer_log")
[ -f "$inner_log" ] || fail "no inner log in $outer_log: $out"
grep -qx nested-ran "$inner_log" || fail "the inner command did not run under the outer lock: $out"
pass "a nested call runs under the outer lock"

# 4. While a dev container of another project of this repo runs, the wrapper refuses to start; a dev
# container of the wrapper's own project (a run's idle stack, scripts/stack.sh) is not another runner.
dev_limits=(--cpus 1 --memory 1280m --memory-swap 1280m --label com.docker.compose.service=dev)
holder "${dev_limits[@]}" --label com.docker.compose.project=exclusive-selftest-other
expect_refusal 3 "another dev or postgres runner is active"
expect_refusal 3 "another dev or postgres runner is active" --starts oracle
remove_holders
holder --cpus 1 --memory 1024m --memory-swap 1024m --label com.docker.compose.service=postgres \
  --label com.docker.compose.project=exclusive-selftest-other
expect_refusal 3 "another dev or postgres runner is active" --starts postgres
remove_holders
pass "a running dev or postgres container of another project refuses every start"
holder "${dev_limits[@]}" --label com.docker.compose.project=exclusive-selftest-own
out=$(COMPOSE_PROJECT_NAME=exclusive-selftest-own wrapper exclusive-selftest -- true) || fail "the run's own dev container refused the start: $out"
set +e
msg=$(COMPOSE_PROJECT_NAME=exclusive-selftest-elsewhere wrapper exclusive-selftest -- true 2>&1)
status=$?
set -e
[ "$status" -eq 3 ] || fail "the same container did not refuse a wrapper of another project (exit $status): $msg"
remove_holders
pass "a dev container of the wrapper's own project does not refuse, and refuses a wrapper of another project"

# 5. A running dc container missing either limit makes every start refuse.
for limits in "" "--cpus 0.1" "--memory 64m --memory-swap 64m"; do
  # shellcheck disable=SC2086
  holder $limits
  expect_refusal 4 "has no CPU or memory limit"
  remove_holders
done
pass "an uncapped dc container refuses every start (exit 4)"

# 6. The running total: another container at 2.00 CPUs and 3840 MiB plus dev (1.00, 1280) is
# exactly the budget and runs; 0.01 CPU or 1 MiB more refuses.
holder --cpus 2.0 --memory 3840m --memory-swap 3840m
out=$(wrapper exclusive-selftest -- true) || fail "a start exactly at the budget was refused: $out"
case "$out" in *"budget: 3.00 CPUs and 5120 MiB with the start"*) ;; *) fail "unexpected budget line: $out" ;; esac
remove_holders
holder --cpus 2.01 --memory 3840m --memory-swap 3840m
expect_refusal 4 "running dc containers would hold 3.01 CPUs and 5120 MiB"
remove_holders
holder --cpus 2.0 --memory 3841m --memory-swap 3841m
expect_refusal 4 "running dc containers would hold 3.00 CPUs and 5121 MiB"
remove_holders
pass "the budget is judged on the running total, inclusive at 3.00 CPUs and 5120 MiB"

echo "test_run_exclusive: passed"
