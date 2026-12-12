# Mutation controls in a scratch clone of HEAD (sourced; ported from streaming-reference-platform).
# `controls_setup NAME` makes docs/evidence/raw/NAME-<stamp>/ and a marked, locked scratch clone.
# `control` changes one text of the clone, runs the pytest node that guards it in dev, and requires
# it to fail at the assertion under test (the line pytest marks with ">" contains EXPECTED_TEXT).
# `host_control` does the same for a host-side test script, requiring its output to contain
# EXPECTED_TEXT. Both then restore the clone with git and verify the restore; a failed restore
# stops the run. The caller sets -euo pipefail and inherit_errexit, and runs from the repo root.

controls_setup() {  # controls_setup NAME
  repo=$(pwd)
  export UID GID="${GID:-$(id -g)}"
  out="docs/evidence/raw/$1-$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir -p "$out"
  # shellcheck source=scripts/scratch.sh
  source "$repo/scripts/scratch.sh"
  scratch_reclaim "$repo/docs/evidence/raw"   # leftovers of controls that died without their trap
  scratch_create "$repo/docs/evidence/raw"     # marked and locked for this run's lifetime
  trap 'scratch_release' EXIT
  git clone --quiet --local "$repo" "$scratch/repo"
  scratch_rel=${scratch#"$repo"/}
  clone_rel=$scratch_rel/repo
  failures=0
}

mutate() {  # mutate FILE OLD NEW: OLD must occur exactly once in the clone's FILE
  local path="$scratch/repo/$1" text rest
  text=$(cat "$path"; printf x)   # the x keeps trailing newlines through the substitution
  text=${text%x}
  rest=${text//"$2"/}
  [ $(( (${#text} - ${#rest}) / ${#2} )) -eq 1 ] || { echo "FAIL: $1: the mutated text must occur exactly once" >&2; exit 1; }
  printf '%s' "${text/"$2"/"$3"}" > "$path"
  ! git -C "$scratch/repo" diff --quiet || { echo "FAIL: $1: the mutation changed nothing" >&2; exit 1; }
}

verdict() {  # verdict NAME FAILED_AT_EXPECTED EXPECTED STATUS REPORT: count the control, then restore
  if [ "$2" = yes ]; then
    echo "ok: $1 fails at: $3"
  else
    echo "FAIL: $1: exit $4, expected failure text not found (see $5)" >&2
    failures=$((failures + 1))
  fi
  restore "$1"
}

restore() {  # restore NAME: put the clone back to HEAD, or stop the run
  git -C "$scratch/repo" checkout --quiet -- .
  if ! git -C "$scratch/repo" diff --quiet; then
    echo "FAIL: restoring the clone after $1 failed; stopping" >&2
    exit 1
  fi
}

crashed() {  # crashed REPORT: the failing test died of a programming error, not at its assertion (a KeyError on the line under test
  # is a crash on the way, not the comparison that was meant to fail; round 5, decision 0008 item 8)
  grep -qE '^E +(KeyError|IndexError|TypeError|AttributeError|NameError|UnboundLocalError)' "$1"
}

# control NAME FILE OLD NEW TEST EXPECTED_TEXT [ENV=VALUE...]: TEST is a pytest node id
control() {
  local name=$1 file=$2 old=$3 new=$4 test=$5 expected=$6 status hit=no
  shift 6
  mutate "$file" "$old" "$new"
  set +e
  docker compose run --rm --no-deps dev env "$@" sh -c 'cd "$1" && python -m pytest -q -x "$2" > "$3" 2>&1' \
    sh "$clone_rel" "$test" "/workspace/$out/$name.txt" > "$out/$name.run.log" 2>&1
  status=$?
  set -e
  # the line pytest marks with ">" is where the test failed; it must be the assertion under test
  grep -E '^>' "$out/$name.txt" > "$out/$name.failed-at" || true
  if [ "$status" -ne 0 ] && grep -q "FAILED" "$out/$name.txt" && grep -qF -- "$expected" "$out/$name.failed-at" && ! crashed "$out/$name.txt"; then
    hit=yes
  fi
  verdict "$name" "$hit" "$expected" "$status" "$out/$name.txt"
}

# run_control NAME FILE OLD NEW EXPECTED_TEXT CMD...: mutate, run CMD (output to $out/NAME.txt), and require
# a nonzero exit with EXPECTED_TEXT in the output
run_control() {
  local name=$1 file=$2 old=$3 new=$4 expected=$5 status hit=no
  shift 5
  mutate "$file" "$old" "$new"
  set +e
  "$@" > "$out/$name.txt" 2>&1
  status=$?
  set -e
  if [ "$status" -ne 0 ] && grep -qF -- "$expected" "$out/$name.txt"; then
    hit=yes
  fi
  verdict "$name" "$hit" "$expected" "$status" "$out/$name.txt"
}

# host_control NAME FILE OLD NEW EXPECTED_TEXT CMD...: CMD runs on the host with ERREXIT_SOURCE pointing at
# the mutated clone
host_control() {
  local name=$1 file=$2 old=$3 new=$4 expected=$5
  shift 5
  run_control "$name" "$file" "$old" "$new" "$expected" env ERREXIT_SOURCE="$scratch/repo" "$@"
}

# clone_control NAME FILE OLD NEW EXPECTED_TEXT CMD...: CMD runs inside the mutated clone (with its own
# compose file, so its oracle/ and expectations are the ones mounted)
clone_control() {
  local name=$1 file=$2 old=$3 new=$4 expected=$5
  shift 5
  run_control "$name" "$file" "$old" "$new" "$expected" bash -c 'cd "$1" && shift && "$@"' _ "$scratch/repo" "$@"
}

# committed_control NAME FILE OLD NEW EXPECTED_TEXT CMD...: like clone_control, but the mutation is committed in
# the clone first, so a test that itself clones HEAD (a drift test) sees it; the clone is reset after.
committed_control() {
  local name=$1 file=$2 old=$3 new=$4 expected=$5 status hit=no head
  shift 5
  head=$(git -C "$scratch/repo" rev-parse HEAD)
  mutate "$file" "$old" "$new"
  git -C "$scratch/repo" -c user.name=control -c user.email=control@localhost commit -q -a -m "control $name"
  set +e
  bash -c 'cd "$1" && shift && "$@"' _ "$scratch/repo" "$@" > "$out/$name.txt" 2>&1
  status=$?
  set -e
  if [ "$status" -ne 0 ] && grep -qF -- "$expected" "$out/$name.txt"; then
    hit=yes
  fi
  git -C "$scratch/repo" reset -q --hard "$head"
  [ "$(git -C "$scratch/repo" rev-parse HEAD)" = "$head" ] || { echo "FAIL: resetting the clone after $name failed; stopping" >&2; exit 1; }
  verdict "$name" "$hit" "$expected" "$status" "$out/$name.txt"
}

# db_control NAME FILE OLD NEW TEST EXPECTED_TEXT: like control, but the pytest node runs in a fresh database stack started
# from the mutated clone (scripts/stack_run.sh of the clone: its compose file, its db/init, its tests)
db_control() {
  local name=$1 file=$2 old=$3 new=$4 test=$5 expected=$6 status hit=no
  mutate "$file" "$old" "$new"
  set +e
  bash "$scratch/repo/scripts/stack_run.sh" python -m pytest -q -x -p no:cacheprovider "$test" > "$out/$name.txt" 2>&1
  status=$?
  set -e
  grep -E '^>' "$out/$name.txt" > "$out/$name.failed-at" || true
  if [ "$status" -ne 0 ] && grep -q "FAILED" "$out/$name.txt" && grep -qF -- "$expected" "$out/$name.failed-at" && ! crashed "$out/$name.txt"; then
    hit=yes
  fi
  verdict "$name" "$hit" "$expected" "$status" "$out/$name.txt"
}
