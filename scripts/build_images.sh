#!/usr/bin/env bash
# Build every image from the current tree and label it with HEAD's git tree hash (workspace rule:
# live evidence must run the committed code). Refuses a tree with uncommitted or untracked files
# (ignored files such as build/ and docs/evidence/raw/ do not count), so the label is true; the
# compose check fails when a running image's jobs.tree differs from HEAD's tree.
# The images are tagged with the run's own tag, TDV_IMAGE_TAG (scripts/run_project.sh sets it; decision 0011), never a
# tag another clone's build could overwrite; a build whose three images already carry the tag is skipped (one build per
# run project, whichever target of the run asks first).
# Usage: bash scripts/build_images.sh [--allow-dirty]   (dirty builds are labelled dirty-<tree>, which
# the compose check rejects)
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
tag=${TDV_IMAGE_TAG:-}
[[ "$tag" =~ ^run-[a-z0-9]+-[0-9]{8}t[0-9]{6}z-[0-9a-f]{6}$ ]] || { echo "build_images: TDV_IMAGE_TAG is not a run tag; run through scripts/run_project.sh (make build)" >&2; exit 1; }
export UID GID="${GID:-$(id -g)}"
porcelain=$(git -C "$repo" status --porcelain)
tree=$(git -C "$repo" rev-parse 'HEAD^{tree}')
if [ -n "$porcelain" ]; then
  [ "${1:-}" = "--allow-dirty" ] || { echo "build_images: the working tree is not clean; commit first (or --allow-dirty)" >&2; exit 1; }
  tree="dirty-$tree"
fi
if docker image inspect "dc-table-diff-verifier-dev:$tag" "dc-table-diff-verifier-oracle:$tag" "dc-table-diff-verifier-secrets:$tag" > /dev/null 2>&1; then
  echo "build_images: the images tagged $tag already exist; not building again"
  exit 0
fi
export TDV_TREE=$tree
echo "build_images: tree $tree"
docker compose --project-directory "$repo" -f "$repo/compose.yaml" --profile '*' build
