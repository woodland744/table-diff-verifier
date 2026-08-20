#!/usr/bin/env bash
# Vendor the streaming-reference-platform phase fixtures this project compares (R18), read-only: `git show <ref>:<path>` from
# the released repository, never a checkout or a write there. Each vendored file's origin and SHA-256 go into
# fixtures/SOURCES.json. The released repo is named by TDV_RELEASES (no default: a path is a host detail); --check needs no
# access to it and fails when a vendored file differs from its recorded hash.
# Usage: TDV_RELEASES=/path/to/Releases/DC bash scripts/vendor_fixtures.sh [--check]
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
origin=streaming-reference-platform
ref=master
files=(retro-correction)
source_dir=booking-analytics/fixtures/expected

check() {
  local name want got bad=0
  for name in "${files[@]}"; do
    want=$(sed -n "s/.*\"sha256\": \"\([0-9a-f]\{64\}\)\", \"target\": \"fixtures\/streaming\/$name.json\".*/\1/p" fixtures/SOURCES.json)
    got=$(sha256sum "fixtures/streaming/$name.json" | cut -d' ' -f1)
    if [ -z "$want" ] || [ "$want" != "$got" ]; then
      echo "vendor_fixtures: fixtures/streaming/$name.json does not match fixtures/SOURCES.json" >&2
      bad=1
    fi
  done
  [ "$bad" -eq 0 ] || return 1
  echo "vendor_fixtures: ${#files[@]} vendored file(s) match fixtures/SOURCES.json"
}

if [ "${1:-}" = "--check" ]; then
  check
  exit
fi
[ "$#" -eq 0 ] || { echo "usage: vendor_fixtures.sh [--check]" >&2; exit 2; }
releases=${TDV_RELEASES:?set TDV_RELEASES to the directory holding the released DC repositories ($origin)}
source_repo="$releases/$origin"
git -C "$source_repo" rev-parse --verify --quiet "$ref^{commit}" > /dev/null || { echo "vendor_fixtures: $origin has no $ref" >&2; exit 1; }
head_commit=$(git -C "$source_repo" rev-parse "$ref")
mkdir -p fixtures/streaming
entries=()
for name in "${files[@]}"; do
  path="$source_dir/$name.json"
  last=$(git -C "$source_repo" log -1 --format=%H "$ref" -- "$path")
  git -C "$source_repo" show "$ref:$path" > "fixtures/streaming/$name.json"
  hash=$(sha256sum "fixtures/streaming/$name.json" | cut -d' ' -f1)
  entries+=("  {\"origin\": \"$origin\", \"ref\": \"$ref\", \"ref_commit\": \"$head_commit\", \"path\": \"$path\", \"last_changed_commit\": \"$last\", \"sha256\": \"$hash\", \"target\": \"fixtures/streaming/$name.json\"}")
done
{
  echo "["
  last_index=$((${#entries[@]} - 1))
  for i in "${!entries[@]}"; do
    if [ "$i" -lt "$last_index" ]; then echo "${entries[$i]},"; else echo "${entries[$i]}"; fi
  done
  echo "]"
} > fixtures/SOURCES.json
check
