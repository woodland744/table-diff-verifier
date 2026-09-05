#!/usr/bin/env bash
# Controls for the oracle container (KTD10): oracle/check.py passes as composed, and fails when the
# the analyzer's code is put into the container, whatever its name or place:
#   (1) src/ mounted under /oracle (the mount set, the walk, and the name layer);
#   (2) the package mounted into site-packages (importable, and not in the image manifest);
#   (3) a src/ module under an innocent name inside /oracle (the walk: unexpected_in_oracle);
#   (4) a src/ module under an innocent name outside /oracle (only the walk by content can see it);
#   (5) an image file whose content was replaced by a src/ module (the walk: changed);
#   (6) a src/ module under /sysdata, a directory that only starts like /sys (the walk skips exactly
#       /proc, /sys and /dev);
#   (7) a src/ module mounted under /dev/shm, which the walk skips (the mount table must show it, KTD38);
#   (8) a PYTHON* variable the image does not set; (9) the check run without -I (self-hardening, KTD38).
# Each run is a `compose run` of the oracle service with one extra read-only mount.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$repo"
export UID GID="${GID:-$(id -g)}"
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }
mkdir -p docs/evidence/raw
scratch=$(mktemp -d "$repo/docs/evidence/raw/oracle-selftest.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
site=/usr/local/lib/python3.12/site-packages

oracle() {  # oracle NAME EXTRA_RUN_ARGS... [-- COMMAND...]: sets status and report_file (the check's output)
  local name=$1 args=() command=()
  shift
  while [ $# -gt 0 ] && [ "$1" != -- ]; do args+=("$1"); shift; done
  [ $# -gt 0 ] && { shift; command=("$@"); }
  set +e
  bash scripts/run_exclusive.sh --starts oracle "oracle-selftest-$name" -- \
    docker compose run --rm --no-deps "${args[@]}" oracle "${command[@]}" > "$scratch/$name.out" 2>&1
  status=$?
  set -e
  report_file=$(sed -n 's/^log: //p' "$scratch/$name.out")
  [ -f "$report_file" ] || { echo "FAIL: no log for $name: $(cat "$scratch/$name.out")" >&2; exit 1; }
}
has() { grep -qxF -- "$1" "$report_file"; }       # has LINE: the report holds this exact line
mentions() { grep -qF -- "$1" "$report_file"; }   # mentions TEXT: the report contains it

oracle composed
if [ "$status" -eq 0 ] && has '  "result": "passed"' && has '  "walk_problems": [],' && has '  "mounts_ok": true,' \
   && has '  "forbidden_paths": [],' && has '  "packages_importable": [],' && has '  "replay_problems": [],' \
   && has '  "replay_cases": 332,' && has "  \"uid\": $UID,"; then
  pass "the oracle check passes as composed: clean walk, the replay of all 332 cases, the host uid"
else fail "the oracle check failed as composed (exit $status): $(cat "$report_file")"; fi

oracle extra-mount -v "$repo/src:/oracle/src:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && has '  "mounts_ok": false,' \
   && mentions '"unexpected_in_oracle /oracle/src/table_diff/__init__.py"' \
   && has '    "/oracle/src/table_diff"'; then
  pass "src/ mounted under /oracle fails the walk, the mount set and the name layer"
else fail "src/ under /oracle: exit $status: $(cat "$report_file")"; fi

oracle site-packages -v "$repo/src/table_diff:$site/table_diff:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && has '    "table_diff"' \
   && mentions "\"not_in_image $site/table_diff/__init__.py\""; then
  pass "the package mounted into site-packages fails the walk and is importable"
else fail "site-packages mount: exit $status: $(cat "$report_file")"; fi

oracle renamed-inside -v "$repo/src/table_diff/__init__.py:/oracle/notes.py:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions '"unexpected_in_oracle /oracle/notes.py"' \
   && has '  "forbidden_paths": [],' && has '  "packages_importable": [],'; then
  pass "a src/ module renamed inside /oracle fails the walk (the name layer sees nothing)"
else fail "a src/ module renamed inside /oracle: exit $status: $(cat "$report_file")"; fi

oracle renamed-outside -v "$repo/src/table_diff/__init__.py:$site/helpers_util.py:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions "\"not_in_image $site/helpers_util.py\"" \
   && has '  "mounts_ok": true,' && has '  "forbidden_paths": [],' && has '  "packages_importable": [],'; then
  pass "a src/ module renamed outside /oracle fails the walk by content alone"
else fail "a src/ module renamed outside /oracle: exit $status: $(cat "$report_file")"; fi

oracle replaced -v "$repo/src/table_diff/__init__.py:/usr/local/lib/python3.12/json/tool.py:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions '"changed /usr/local/lib/python3.12/json/tool.py"' \
   && has '  "mounts_ok": true,' && has '  "forbidden_paths": [],'; then
  pass "an image file replaced by a src/ module fails the walk by content alone"
else fail "an image file replaced by a src/ module: exit $status: $(cat "$report_file")"; fi

oracle sys-lookalike -v "$repo/src/table_diff/__init__.py:/sysdata/helpers.py:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions '"not_in_image /sysdata/helpers.py"'; then
  pass "a directory that only starts like /sys is walked (only /proc, /sys and /dev themselves are skipped)"
else fail "a src/ module under /sysdata: exit $status: $(cat "$report_file")"; fi

oracle dev-shm -v "$repo/src/table_diff:/dev/shm/helpers:ro"
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions '"unexpected_mount /dev/shm/helpers"' \
   && has '  "walk_problems": [],'; then
  pass "a src/ mount under /dev/shm, which the walk skips, fails the mount table"
else fail "a src/ mount under /dev/shm: exit $status: $(cat "$report_file")"; fi

oracle python-env -e PYTHONPATH=/canary-7f3a
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions '"python_env PYTHONPATH"' \
   && ! mentions canary-7f3a; then
  pass "a PYTHON* variable the image does not set fails (its name only)"
else fail "a PYTHON* variable: exit $status: $(cat "$report_file")"; fi

oracle not-isolated -- python /oracle/bin/check.py
if [ "$status" -eq 1 ] && has '  "result": "failed"' && mentions '"not_isolated"'; then
  pass "the check run without -I fails"
else fail "the check run without -I: exit $status: $(cat "$report_file")"; fi

[ "$failures" -eq 0 ] || { echo "test_oracle_isolation: $failures failure(s)" >&2; exit 1; }
echo "test_oracle_isolation: passed"
