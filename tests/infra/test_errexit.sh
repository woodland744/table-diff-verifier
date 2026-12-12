#!/usr/bin/env bash
# Mutation checks for the errexit trap (workspace CLAUDE.md): a failing inner command must fail
# its step, at that step, instead of being swallowed. bash ignores set -e inside a function called
# from if, &&, || or !, and never checks a command substitution used as an argument. Each case runs
# a copy of the script in a temporary directory with docker and git replaced by a shim that fails
# one chosen call and logs every call; no container is touched. Every case has a control in which
# nothing fails, so a case cannot pass because the script never got that far.
#   ERREXIT_SOURCE=DIR takes the scripts from DIR instead of the repo, so the same checks can be
#   shown to fail on a broken copy (scripts/m0_controls.sh).
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
src=${ERREXIT_SOURCE:-$repo}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }

# The shim: logs "docker ARGS" or "git ARGS" and exits 1 when the call matches SHIM_FAIL (an ERE).
# `docker compose ... config --format json` answers with dev's limits, as run_exclusive.sh reads them.
mkdir -p "$work/bin"
cat > "$work/bin/shim" <<'EOF'
#!/usr/bin/env bash
tool=$(basename "$0")
echo "$tool $*" >> "$SHIM_LOG"
if [[ "$tool $*" =~ $SHIM_FAIL ]]; then exit 1; fi
case "$tool $*" in
  "docker image inspect dc-table-diff-verifier-"*) exit 1 ;;   # no image of the run exists, so the teardown's tag removal has nothing to do
  "git rev-parse"*|*" rev-parse HEAD") echo 0123456789abcdef0123456789abcdef01234567 ;;
  "docker compose"*"config --format json"*)
    printf '{\n  "services": {\n    "dev": {\n      "cpus": 1,\n      "mem_limit": "1342177280"\n    }\n  }\n}\n' ;;
esac
exit 0
EOF
chmod +x "$work/bin/shim"
ln -s shim "$work/bin/docker"
ln -s shim "$work/bin/git"

# run CASE FAIL_PATTERN CMD...: runs CMD under the shim; sets status, log and output.
run() {
  local name=$1 pattern=$2
  shift 2
  log="$work/$name.calls"
  : > "$log"
  set +e
  output=$(SHIM_LOG="$log" SHIM_FAIL="$pattern" PATH="$work/bin:$PATH" env -u RUN_EXCLUSIVE_HOLDER \
    -u RUN_EXCLUSIVE_LOCK "$@" 2>&1)
  status=$?
  set -e
}

copy() {  # copy CASE FILE...: a scratch repo holding these files from the source
  local root="$work/$1" f
  shift
  for f in "$@"; do
    mkdir -p "$root/$(dirname "$f")"
    cp "$src/$f" "$root/$f"
  done
  mkdir -p "$root/docs/evidence/raw"
  echo "$root"
}

# 1. docker_facts.sh: a failing git status fails the facts instead of recording a clean tree.
root=$(copy facts scripts/docker_facts.sh)
run facts '^git .*status' bash "$root/scripts/docker_facts.sh" "$work/facts-out"
if [ "$status" -ne 0 ] && [ ! -s "$work/facts-out/host.json" ]; then pass "docker_facts.sh fails on a failing git status"
else fail "docker_facts.sh recorded facts after git status failed (exit $status)"; fi
rm -rf "$work/facts-out"
run facts-control 'never-matches' bash "$root/scripts/docker_facts.sh" "$work/facts-out"
if [ "$status" -eq 0 ] && grep -q '"git_dirty": false' "$work/facts-out/host.json"; then pass "control: docker_facts.sh succeeds"
else fail "control: docker_facts.sh failed (exit $status): $output"; fi

# 2. run_exclusive.sh: a failing docker ps (the dev-runner guard) refuses instead of reading as
# "no runner active" and running the command.
root=$(copy exclusive scripts/run_exclusive.sh)
run exclusive '^docker ps' bash "$root/scripts/run_exclusive.sh" errexit-case -- echo COMMAND-RAN
if [ "$status" -ne 0 ] && ! grep -rqs COMMAND-RAN "$root/docs/evidence/raw"; then
  pass "run_exclusive.sh stops at a failing docker ps"
else fail "run_exclusive.sh ran the command after docker ps failed (exit $status): $output"; fi
run exclusive-control 'never-matches' bash "$root/scripts/run_exclusive.sh" errexit-case -- echo COMMAND-RAN
if [ "$status" -eq 0 ] && grep -rqs COMMAND-RAN "$root/docs/evidence/raw"; then pass "control: run_exclusive.sh runs the command"
else fail "control: run_exclusive.sh did not run the command (exit $status): $output"; fi

# 3. run_project.sh down: a failing docker ps while checking ownership refuses (exit 3) before
# any teardown, instead of reading as "nothing exists" and tearing down.
root=$(copy project scripts/run_project.sh scripts/lib_teardown.sh)
project=dc-table-diff-verifier-run-ci-20261014t000000z-abcdef
token=0123456789abcdef0123456789abcdef
sleep 0 &
dead_pid=$!
wait "$dead_pid"
mkdir -p "$root/docs/evidence/raw/.run-owner"
echo "$token $dead_pid" > "$root/docs/evidence/raw/.run-owner/$project"
run project '^docker ps -aq' bash "$root/scripts/run_project.sh" down "$project" "$token"
if [ "$status" -eq 3 ] && ! grep -q "^docker compose" "$log"; then pass "run_project.sh down refuses at a failing docker ps"
else fail "run_project.sh down went on after docker ps failed (exit $status): $(tr '\n' ';' < "$log")"; fi
run project-control 'never-matches' bash "$root/scripts/run_project.sh" down "$project" "$token"
if [ "$status" -eq 0 ] && grep -q "^docker compose .* -p $project --profile \* down -v --remove-orphans" "$log"; then
  pass "control: run_project.sh down tears down its own project"
else fail "control: run_project.sh down did not tear down (exit $status): $output"; fi

# 4. lib_teardown.sh: a failing docker stop of a running one-off fails the teardown before down.
root=$(copy teardown scripts/lib_teardown.sh)
cat > "$work/teardown-case.sh" <<'EOF'
set -euo pipefail
shopt -s inherit_errexit
source "$1/scripts/lib_teardown.sh"
docker() {  # one running one-off, then the shim for everything else
  if [ "$1 $2" = "ps -aq" ] && ! grep -q "compose" "$SHIM_LOG"; then echo oneoff1; fi
  command docker "$@"
}
set +e
( set -e; teardown_project proj-x "$1" "$1/teardown.log" )
rc=$?
set -e
echo "teardown exit $rc"
exit "$rc"
EOF
run teardown '^docker stop' bash "$work/teardown-case.sh" "$root"
if [ "$status" -ne 0 ] && ! grep -q "^docker compose" "$log"; then pass "teardown_project stops at a failing docker stop"
else fail "teardown_project went on after docker stop failed (exit $status): $(tr '\n' ';' < "$log")"; fi
run teardown-control 'never-matches' bash "$work/teardown-case.sh" "$root"
if [ "$status" -eq 0 ] && grep -q "^docker stop -t 10 oneoff1" "$log" && grep -q "^docker compose" "$log"; then
  pass "control: teardown_project stops the one-off and runs down"
else fail "control: teardown_project failed (exit $status): $output"; fi

[ "$failures" -eq 0 ] || { echo "test_errexit: $failures failure(s)" >&2; exit 1; }
echo "test_errexit: passed"
