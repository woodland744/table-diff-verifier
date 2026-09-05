#!/usr/bin/env bash
# The hand-written expectations come first (plan KTD10, U4): the commit that first adds docs/comparison-rules.md, tests/expected/matrix.tsv, the
# commit that first adds each case's expected-impact.json and the commit that first adds oracle/replay.py are each an
# ancestor of (and different from) the commit that first adds any engine file under src/table_diff/, and the
# expectations commit touches no src/ file. Controls, in synthetic repositories: the right order passes; an engine
# file committed first fails; an expectations commit that also adds engine code fails; a repository whose
# expectations were never committed fails (an empty answer must not pass). Pure bash and git, on the host.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

ENGINE=(src/table_diff/identifiers.py src/table_diff/catalog.py src/table_diff/rules.py src/table_diff/compare.py)
EXPECTATIONS=(docs/comparison-rules.md tests/expected/matrix.tsv oracle/replay.py)

first_commit() {  # first_commit REPO PATH: the commit that first added PATH, or nothing
  git -C "$1" log --diff-filter=A --reverse --format=%H -- "$2" | sed -n 1p
}

order_problems() {  # order_problems REPO: one line per problem, nothing when the order is right
  local dir=$1 path exp eng cases
  for path in "${EXPECTATIONS[@]}"; do
    exp=$(first_commit "$dir" "$path")
    [ -n "$exp" ] || { echo "$path was never committed"; continue; }
    if [ "$(git -C "$dir" diff-tree --root --no-commit-id --name-only -r "$exp" | grep -c '^src/' || true)" -ne 0 ]; then
      echo "the commit that adds $path also touches src/"
    fi
    for path_engine in "${ENGINE[@]}"; do
      eng=$(first_commit "$dir" "$path_engine")
      [ -n "$eng" ] || continue   # engine files that do not exist yet cannot be too early
      if [ "$eng" = "$exp" ] || ! git -C "$dir" merge-base --is-ancestor "$exp" "$eng"; then
        echo "$path_engine is not committed after $path"
      fi
    done
  done
  cases=$(git -C "$dir" ls-files 'fixtures/cases/*/expected.json')
  [ -n "$cases" ] || echo "no case expectation was ever committed"
  while read -r path; do
    [ -n "$path" ] || continue
    exp=$(first_commit "$dir" "$path")
    for path_engine in "${ENGINE[@]}"; do
      eng=$(first_commit "$dir" "$path_engine")
      [ -n "$eng" ] || continue
      if [ "$eng" = "$exp" ] || ! git -C "$dir" merge-base --is-ancestor "$exp" "$eng"; then
        echo "$path_engine is not committed after $path"
      fi
    done
  done <<< "$cases"
}

mkrepo() {  # mkrepo NAME: an empty repository with a committer
  local dir="$work/$1"
  git init -q "$dir"
  git -C "$dir" config user.name t
  git -C "$dir" config user.email t@localhost
  echo "$dir"
}
put() {  # put DIR MESSAGE PATH...: commit these files
  local dir=$1 message=$2 path
  shift 2
  for path in "$@"; do
    mkdir -p "$dir/$(dirname "$path")"
    echo "$path $message" > "$dir/$path"
  done
  git -C "$dir" add -- "$@"
  git -C "$dir" commit -q -m "$message"
}

problems=$(order_problems "$repo")
if [ -z "$problems" ]; then pass "the repository's own history has the expectations before any engine file"
else fail "the repository's order: $problems"; fi

good=$(mkrepo good)
put "$good" expectations docs/comparison-rules.md tests/expected/matrix.tsv fixtures/cases/a/expected.json
put "$good" oracle oracle/replay.py
put "$good" engine src/table_diff/compare.py
problems=$(order_problems "$good")
[ -z "$problems" ] && pass "control: expectations, oracle, then engine passes" || fail "control: the right order failed: $problems"

early=$(mkrepo early)
put "$early" engine src/table_diff/compare.py
put "$early" expectations docs/comparison-rules.md tests/expected/matrix.tsv fixtures/cases/a/expected.json
put "$early" oracle oracle/replay.py
problems=$(order_problems "$early")
case "$problems" in *"src/table_diff/compare.py is not committed after tests/expected/matrix.tsv"*) pass "control: an engine file committed first is found" ;;
  *) fail "control: an early engine file was not found: $problems" ;; esac

mixed=$(mkrepo mixed)
put "$mixed" together docs/comparison-rules.md tests/expected/matrix.tsv src/table_diff/compare.py fixtures/cases/a/expected.json oracle/replay.py
problems=$(order_problems "$mixed")
case "$problems" in *"also touches src/"*) pass "control: an expectations commit that also adds engine code is found" ;;
  *) fail "control: a mixed commit was not found: $problems" ;; esac

none=$(mkrepo none)
put "$none" unrelated README.md
problems=$(order_problems "$none")
case "$problems" in *"was never committed"*) pass "control: expectations that were never committed fail" ;;
  *) fail "control: missing expectations were not found: $problems" ;; esac

[ "$failures" -eq 0 ] || { echo "test_commit_order: $failures failure(s)" >&2; exit 1; }
echo "test_commit_order: passed"
