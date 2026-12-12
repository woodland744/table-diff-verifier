#!/usr/bin/env bash
# Nothing tracked that should not be (workspace rule: stage explicit paths). Every tracked file under docs/evidence/raw lives
# under raw/m<N>/ (a force-added, cited evidence file), and nowhere in the tree is a bytecode file, a cache, a run lock or
# marker, a scratch directory, a facts directory, a build output or password material (*.pw, pgpass) tracked. 04b784a tracked 484 scratch files and four .pyc
# files by force-adding whole directories (the raw directory is git-ignored, so only `git add -f` can stage it).
# Controls, in synthetic repositories: a clean tree passes; each kind of stray file fails, and the problem is named.
# Pure bash and git: runs on the host in test-host.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failures=0

problems() {  # problems REPO: one line per tracked path that should not be, nothing when the tree is clean
  local dir=$1 listing
  listing=$(git -C "$dir" ls-files)
  { printf '%s\n' "$listing" | grep -E '^docs/evidence/raw/' | grep -vE '^docs/evidence/raw/m[0-9]+/' || true
    printf '%s\n' "$listing" | grep -E '(^|/)(__pycache__|\.pytest_cache|\.run-owner|build|dist)/|\.pyc$|\.egg-info/|(^|/)facts-[^/]+/|(^|/)\.tdv-scratch|(^|/)scratch\.[^/]+/|\.run_exclusive\.lock$|\.tmp$|\.pw$|(^|/)\.?pgpass$' || true
  } | sort -u
}

newrepo() {  # newrepo NAME: an empty repository with the ignore file of the real one
  local dir="$work/$1"
  git init -q "$dir"
  cp "$repo/.gitignore" "$dir/.gitignore"
  mkdir -p "$dir/docs/evidence/raw/m3" "$dir/src/pkg"
  echo ok > "$dir/docs/evidence/raw/m3/m3-a.log"
  echo ok > "$dir/src/pkg/a.py"
  git -C "$dir" add -f -- .gitignore docs/evidence/raw/m3/m3-a.log src/pkg/a.py
  echo "$dir"
}

expect() {  # expect NAME REPO WANT(clean|fails) [TEXT]
  local out
  out=$(problems "$2")
  if [ "$3" = clean ] && [ -z "$out" ]; then echo "ok: $1"
  elif [ "$3" = fails ] && grep -qF -- "${4:-}" <<< "$out"; then echo "ok: $1 (found: $4)"
  else echo "FAIL: $1: $3 ${4:-}: ${out:-nothing}" >&2; failures=$((failures + 1)); fi
}

expect "the real tree is clean" "$repo" clean
clean=$(newrepo clean)
expect "a synthetic clean tree passes" "$clean" clean
stray() {  # stray NAME PATH: a repository with one forced stray file
  local dir
  dir=$(newrepo "$1")
  mkdir -p "$dir/$(dirname "$2")"
  echo x > "$dir/$2"
  git -C "$dir" add -f -- "$2"
  expect "$1" "$dir" fails "$2"
}
stray "a raw file outside raw/m<N>/ fails" docs/evidence/raw/m1-controls-20261203T234708Z/x.txt
stray "a loose raw log fails" docs/evidence/raw/check-compose.log
stray "a run lock fails" docs/evidence/raw/.run_exclusive.lock
stray "a facts directory fails" docs/evidence/raw/m3/facts-20261204T0/containers.json
stray "bytecode fails" src/pkg/__pycache__/a.cpython-312.pyc
stray "a lone .pyc fails" src/pkg/a.pyc
stray "a pytest cache fails" .pytest_cache/v/cache/lastfailed
stray "a scratch directory fails" docs/evidence/raw/m3/scratch.AbC123/x
stray "a run-owner marker fails" docs/evidence/raw/m3/.run-owner/p
stray "a build output fails" build/lib/x.py
stray "an egg-info fails" src/x.egg-info/PKG-INFO
stray "a password file fails" docs/evidence/raw/m1/diff_reader.pw
stray "a passfile fails" .pgpass
[ "$failures" -eq 0 ] || exit 1
echo "test_tracked_files: passed"
