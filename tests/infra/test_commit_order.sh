#!/usr/bin/env bash
# The hand-written expectations come first (plan KTD10, U4): the commit that first adds docs/comparison-rules.md, tests/expected/matrix.tsv, the
# commit that first adds each case's expected-impact.json and the commit that first adds oracle/replay.py are each an
# ancestor of (and different from) the commit that first adds any engine file under src/table_diff/, and the
# expectations commit touches no src/ file. Controls, in synthetic repositories: the right order passes; an engine
# file committed first fails; an expectations commit that also adds engine code fails; a repository whose
# expectations were never committed fails (an empty answer must not pass). Every later edit of those files (from the first
# engine commit on) must be named in tests/infra/commit_order_allowlist.txt with a reason, one `<sha> <reason>` line each; an
# unlisted edit, an entry that names no such edit, and an entry without a reason fail. Pure bash and git, on the host.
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

edit_paths=("${EXPECTATIONS[@]}" 'tests/expected/*' ':(glob)fixtures/cases/*/expected.json' ':(glob)fixtures/cases/*/case.json')

later_edits() {  # later_edits REPO ALLOWLIST: problems with edits of the expectations from the first engine commit on
  local dir=$1 allow=$2 first="" eng path commit short listed sha reason edited=""
  for path in "${ENGINE[@]}"; do
    eng=$(first_commit "$dir" "$path")
    [ -n "$eng" ] || continue
    if [ -z "$first" ] || git -C "$dir" merge-base --is-ancestor "$eng" "$first"; then first=$eng; fi
  done
  [ -n "$first" ] || return 0
  while read -r commit; do
    [ -n "$commit" ] || continue
    git -C "$dir" merge-base --is-ancestor "$first" "$commit" || continue
    short=${commit:0:9}
    edited+="$commit "
    listed=no
    if [ -f "$allow" ]; then
      while read -r sha reason; do
        [ -n "$sha" ] && [ "${#sha}" -ge 7 ] && [ "${commit#"$sha"}" != "$commit" ] && listed=yes
      done < "$allow"
    fi
    [ "$listed" = yes ] || echo "commit $short edits $(git -C "$dir" diff-tree --no-commit-id --name-only -r "$commit" -- "${edit_paths[@]}" | tr '\n' ' ')after the engine and is not in the allowlist"
  done < <(git -C "$dir" log --format=%H -- "${edit_paths[@]}")
  if [ -f "$allow" ]; then
    while read -r sha reason; do
      [ -n "$sha" ] || continue
      [ -n "$reason" ] || echo "allowlist entry $sha has no reason"
      case " $edited" in *" $sha"*) ;; *) echo "allowlist entry $sha names no edit of the expectations after the engine" ;; esac
    done < "$allow"
  fi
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

problems=$(later_edits "$repo" "$repo/tests/infra/commit_order_allowlist.txt")
if [ -z "$problems" ]; then pass "every edit of the expectations after the engine is in the allowlist, with a reason"
else fail "later edits: $problems"; fi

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

# later edits, in synthetic repositories
echo "later edit" >> "$good/tests/expected/matrix.tsv"
git -C "$good" commit -q -am "edit after the engine"
edit=$(git -C "$good" rev-parse HEAD)
printf '%s\n' "${edit:0:12} a reason" > "$work/allow-good"
: > "$work/allow-none"
problems=$(later_edits "$good" "$work/allow-good")
[ -z "$problems" ] && pass "control: an edit named in the allowlist passes" || fail "control: a listed edit failed: $problems"
problems=$(later_edits "$good" "$work/allow-none")
case "$problems" in *"edits tests/expected/matrix.tsv after the engine and is not in the allowlist"*) pass "control: an unlisted edit of matrix.tsv after the engine is found" ;;
  *) fail "control: an unlisted edit was not found: $problems" ;; esac
mkdir -p "$good/fixtures/cases/a" && echo changed >> "$good/fixtures/cases/a/case.json"
git -C "$good" add -- fixtures/cases/a/case.json && git -C "$good" commit -q -m "case data edited after the engine"
problems=$(later_edits "$good" "$work/allow-good")
case "$problems" in *"edits fixtures/cases/a/case.json after the engine and is not in the allowlist"*) pass "control: an unlisted edit of case.json after the engine is found" ;;
  *) fail "control: an unlisted edit of case.json after the engine was not found: $problems" ;; esac
git -C "$good" reset -q --hard HEAD~1
printf '%s\n' "${edit:0:12}" > "$work/allow-bare"
problems=$(later_edits "$good" "$work/allow-bare")
case "$problems" in *"has no reason"*) pass "control: an entry without a reason is found" ;; *) fail "control: a bare entry was not found: $problems" ;; esac
printf '%s\n' "${edit:0:12} a reason" "0123456789ab a reason for nothing" > "$work/allow-stale"
problems=$(later_edits "$good" "$work/allow-stale")
case "$problems" in *"names no edit of the expectations after the engine"*) pass "control: an entry that names no edit is found" ;; *) fail "control: a stale entry was not found: $problems" ;; esac
printf '%s\n' "${edit:0:6} too short a prefix" > "$work/allow-short"
problems=$(later_edits "$good" "$work/allow-short")
case "$problems" in *"is not in the allowlist"*) pass "control: a prefix shorter than seven characters names nothing" ;; *) fail "control: a short prefix was accepted: $problems" ;; esac

[ "$failures" -eq 0 ] || { echo "test_commit_order: $failures failure(s)" >&2; exit 1; }
echo "test_commit_order: passed"
