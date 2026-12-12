#!/usr/bin/env bash
# scripts/repeat_pytest.sh with a `make` shim: all-green runs pass; one failing run (the third of four) fails the whole,
# and the failing run is named. Pure bash: runs on the host in test-host.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
shim=$(mktemp -d)
trap 'rm -rf -- "$shim"' EXIT
failures=0

run_with() {  # run_with FAIL_ON_CALL: exit status and output of 4 runs when `make` fails on that call
  printf '#!/usr/bin/env bash\nn=$(cat "%s/n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "%s/n"\n[ "$n" != "%s" ]\n' \
    "$shim" "$shim" "$1" > "$shim/make"
  chmod +x "$shim/make"
  rm -f "$shim/n"
  set +e
  out=$(cd "$repo" && PATH="$shim:$PATH" bash scripts/repeat_pytest.sh 4 tests/x.py 2>&1)
  status=$?
  set -e
}

run_with none
{ [ "$status" -eq 0 ] && [[ "$out" == *"repeat_pytest: passed (4 runs)"* ]] && echo "ok: four green runs pass"; } || { echo "FAIL: green runs: $status $out" >&2; failures=$((failures + 1)); }
run_with 3
{ [ "$status" -eq 1 ] && [[ "$out" == *"run 3/4: exit 1"* ]] && [[ "$out" == *"1 of 4 runs failed"* ]] && [[ "$out" != *"passed"* ]] && echo "ok: a failing third run fails the whole"; } \
  || { echo "FAIL: failing run: $status $out" >&2; failures=$((failures + 1)); }
[ "$failures" -eq 0 ] || exit 1
echo "test_repeat_pytest: passed"
