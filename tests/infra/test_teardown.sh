#!/usr/bin/env bash
# scripts/lib_teardown.sh against a shim `docker`: a running one-off of the project is stopped
# before `down -v --remove-orphans`, anything still labelled with the project after down fails the
# teardown, and a clean teardown logs its proof line. No container is touched.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }

mkdir "$work/bin"
cat > "$work/bin/docker" <<'SHIM'
#!/usr/bin/env bash
# Records each call; `ps` answers $SHIM_PS before down and nothing after, `network ls` answers
# $SHIM_NET after down.
echo "$*" >> "$SHIM_CALLS"
case "$1 $2" in
  "ps -aq") if grep -q "^compose " "$SHIM_CALLS"; then :; else printf '%s' "${SHIM_PS:-}"; fi ;;
  "network ls") if grep -q "^compose " "$SHIM_CALLS"; then printf '%s' "${SHIM_NET:-}"; fi ;;
esac
exit 0
SHIM
chmod +x "$work/bin/docker"

run_case() {  # run_case NAME PS NET: prints the teardown's status
  export SHIM_CALLS="$work/$1.calls" SHIM_PS="$2" SHIM_NET="$3"
  : > "$SHIM_CALLS"
  set +e
  ( set -e; PATH="$work/bin:$PATH"; source "$repo/scripts/lib_teardown.sh"
    teardown_project proj-x "$work" "$work/$1.log" )
  echo $?
  set -e
}

status=$(run_case one-off "oneoff1" "")
stop_line=$(grep -n "^stop -t 10 oneoff1$" "$work/one-off.calls" | cut -d: -f1)
down_line=$(grep -n "^compose --project-directory $work -f $work/compose.yaml -p proj-x --profile \* down -v --remove-orphans --timeout 30$" \
  "$work/one-off.calls" | cut -d: -f1)
if [ "$status" = 0 ] && [ -n "$stop_line" ] && [ -n "$down_line" ] && [ "$stop_line" -lt "$down_line" ] \
   && [ "$(tail -n 1 "$work/one-off.log")" = "teardown: project proj-x has no containers, networks or volumes left" ]; then
  pass "a running one-off is stopped before down, and a clean project passes"
else
  fail "one-off: status $status, stop at '${stop_line}', down at '${down_line}' ($(tr '\n' ';' < "$work/one-off.calls"))"
fi

status=$(run_case leftover "" "net1")
if [ "$status" = 1 ] && grep -q "still has containers, networks or volumes" "$work/leftover.log" \
   && ! grep -q "has no containers" "$work/leftover.log"; then
  pass "a network left after down fails the teardown"
else
  fail "leftover: status $status"
fi

# remove_run_images: exactly this project's three tags are removed, by name, and a bad project name or a tag that
# stays fails. The shim keeps a set of existing refs: `image inspect` succeeds for those, `rmi` deletes one.
cat > "$work/bin/docker" <<'SHIM'
#!/usr/bin/env bash
echo "$*" >> "$SHIM_CALLS"
case "$1 $2" in
  "image inspect") grep -qxF "$3" "$SHIM_REFS" ;;
  "rmi "*) [ -n "${SHIM_KEEP:-}" ] && [ "$2" = "$SHIM_KEEP" ] || { grep -vxF "$2" "$SHIM_REFS" > "$SHIM_REFS.new" || true; mv "$SHIM_REFS.new" "$SHIM_REFS"; } ;;
esac
SHIM
run_images() {  # run_images NAME PROJECT KEEP: prints the status; REFS holds this project's tags, another run's, and :local
  export SHIM_CALLS="$work/$1.calls" SHIM_REFS="$work/$1.refs" SHIM_KEEP="$3"
  local tag=run-ci-20261014t000000z-abcdef
  printf '%s\n' dc-table-diff-verifier-{dev,oracle,secrets}:$tag dc-table-diff-verifier-{dev,oracle,secrets}:run-ci-20261014t000000z-111111 \
    dc-table-diff-verifier-dev:local > "$SHIM_REFS"
  : > "$SHIM_CALLS"
  set +e
  ( set -e; PATH="$work/bin:$PATH"; source "$repo/scripts/lib_teardown.sh"; remove_run_images "$2" "$work/$1.log" )
  echo $?
  set -e
}
mine=dc-table-diff-verifier-run-ci-20261014t000000z-abcdef
status=$(run_images images "$mine" "")
removed=$(grep '^rmi ' "$work/images.calls" | sort | tr '\n' ' ' || true)
want="rmi dc-table-diff-verifier-dev:run-ci-20261014t000000z-abcdef rmi dc-table-diff-verifier-oracle:run-ci-20261014t000000z-abcdef rmi dc-table-diff-verifier-secrets:run-ci-20261014t000000z-abcdef "
if [ "$status" = 0 ] && [ "$removed" = "$want" ] && [ "$(wc -l < "$work/images.refs")" = 4 ] && grep -qxF dc-table-diff-verifier-dev:local "$work/images.refs"; then
  pass "teardown removes exactly the run's three tags and leaves another run's and the shared tag"
else
  fail "images: status $status, removed '$removed'"
fi
status=$(run_images stays "$mine" "dc-table-diff-verifier-oracle:run-ci-20261014t000000z-abcdef")
if [ "$status" = 1 ] && grep -q "is still there" "$work/stays.log"; then pass "a tag that stays fails the teardown"; else fail "stays: status $status"; fi
status=$(run_images badname "dc-table-diff-verifier" "")
if [ "$status" = 1 ] && ! grep -q '^rmi ' "$work/badname.calls"; then pass "a name that is not a run project removes nothing"; else fail "badname: status $status"; fi

[ "$failures" = 0 ] || { echo "test_teardown: $failures failure(s)" >&2; exit 1; }
echo "test_teardown: passed"
