#!/usr/bin/env bash
# scripts/check_stack.sh with stub stack.sh, docker_facts.sh and docker (no container is touched): the work
# runs inside the dev stack between two checks, a failing check or work fails the script, and the stack is
# removed in every case. Each case logs every call, so the order is asserted, not assumed.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
src=$repo
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }

mkdir -p "$work/repo/scripts" "$work/bin"
cp "$src/scripts/check_stack.sh" "$work/repo/scripts/check_stack.sh"
cat > "$work/repo/scripts/stack.sh" <<'STUB'
echo "stack $*" >> "$STUB_LOG"
STUB
cat > "$work/repo/scripts/docker_facts.sh" <<'STUB'
echo "facts $*" >> "$STUB_LOG"
STUB
cat > "$work/bin/docker" <<'STUB'
#!/usr/bin/env bash
echo "docker $*" >> "$STUB_LOG"
case "$*" in *"$STUB_FAIL"*) [ -z "$STUB_FAIL" ] || exit 1 ;; esac
STUB
chmod +x "$work/bin/docker"

run() {  # run NAME FAIL_PATTERN ARGS...: sets status and log
  local name=$1
  log="$work/$name.log"
  : > "$log"
  set +e
  STUB_LOG="$log" STUB_FAIL="$2" COMPOSE_PROJECT_NAME=proj PATH="$work/bin:$PATH" \
    bash "$work/repo/scripts/check_stack.sh" "${@:3}" > /dev/null 2>&1
  status=$?
  set -e
}
calls() { tr '\n' ';' < "$log"; }

run full 'never-matches' F env X=1 python -m pytest
expected='stack up;facts F;docker exec proj-dev-stack python scripts/check_compose.py --facts F --repo .;docker exec proj-dev-stack env X=1 python -m pytest;facts F-after;docker exec proj-dev-stack python scripts/check_compose.py --facts F-after --repo .;stack down;'
if [ "$status" -eq 0 ] && [ "$(calls)" = "$expected" ]; then pass "the work runs between two checks and the stack is removed last"
else fail "unexpected sequence (exit $status): $(calls)"; fi

run no-work 'never-matches' F
if [ "$status" -eq 0 ] && [ "$(calls)" = 'stack up;facts F;docker exec proj-dev-stack python scripts/check_compose.py --facts F --repo .;stack down;' ]; then
  pass "without work there is one check"
else fail "no-work sequence (exit $status): $(calls)"; fi

run work-fails 'pytest' F python -m pytest
if [ "$status" -ne 0 ] && [ "$(calls)" = 'stack up;facts F;docker exec proj-dev-stack python scripts/check_compose.py --facts F --repo .;docker exec proj-dev-stack python -m pytest;stack down;' ]; then
  pass "failing work fails the script, skips the second check and still removes the stack"
else fail "work-fails sequence (exit $status): $(calls)"; fi

run first-check-fails 'check_compose.py --facts F ' F python -m pytest
if [ "$status" -ne 0 ] && [ "$(calls)" = 'stack up;facts F;docker exec proj-dev-stack python scripts/check_compose.py --facts F --repo .;stack down;' ]; then
  pass "a failing first check skips the work and still removes the stack"
else fail "first-check-fails sequence (exit $status): $(calls)"; fi

run second-check-fails 'check_compose.py --facts F-after' F python -m pytest
if [ "$status" -ne 0 ] && grep -q '^stack down$' "$log" && grep -q 'facts F-after' "$log"; then
  pass "a failing second check fails the script, which still removes the stack"
else fail "second-check-fails sequence (exit $status): $(calls)"; fi

[ "$failures" -eq 0 ] || { echo "test_check_stack: $failures failure(s)" >&2; exit 1; }
echo "test_check_stack: passed"
