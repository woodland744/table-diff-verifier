#!/usr/bin/env bash
# Build every image from the current tree and label it with HEAD's git tree hash (workspace rule:
# live evidence must run the committed code). Refuses a tree with uncommitted or untracked files
# (ignored files such as build/ and docs/evidence/raw/ do not count), so the label is true; the
# compose check fails when a running image's jobs.tree differs from HEAD's tree.
# Usage: bash scripts/build_images.sh [--allow-dirty]   (dirty builds are labelled dirty-<tree>, which
# the compose check rejects)
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
export UID GID="${GID:-$(id -g)}"
porcelain=$(git -C "$repo" status --porcelain)
tree=$(git -C "$repo" rev-parse 'HEAD^{tree}')
if [ -n "$porcelain" ]; then
  [ "${1:-}" = "--allow-dirty" ] || { echo "build_images: the working tree is not clean; commit first (or --allow-dirty)" >&2; exit 1; }
  tree="dirty-$tree"
fi
export TDV_TREE=$tree
echo "build_images: tree $tree"
docker compose --project-directory "$repo" -f "$repo/compose.yaml" --profile '*' build
