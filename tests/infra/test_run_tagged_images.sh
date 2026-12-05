#!/usr/bin/env bash
# Run-tagged images (decision 0011), live: two clones at different commits, each with its own run project and its own
# image tag. Clone B builds while clone A's stack runs, and both stacks pass the compose check (one after the other:
# two stacks do not fit the track's CPU budget); every tag is removed at the end and only those. Then the negative
# control: clone B builds under A's tag (the shared-tag case this decision removes), which retags A's images, and A's
# running stack fails with stale_image_tree, so the check proves what the tags are for. Needs the Docker daemon.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
export UID GID="${GID:-$(id -g)}"
mkdir -p "$repo/docs/evidence/raw"
work=$(mktemp -d "$repo/docs/evidence/raw/twoclone.XXXXXX")
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }
# shellcheck source=scripts/lib_teardown.sh
source "$repo/scripts/lib_teardown.sh"

new_run() {  # new_run NAME: sets project_NAME, tag_NAME
  local suffix
  suffix="twoclone-$(date -u +%Y%m%dt%H%M%Sz)-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
  printf -v "project_$1" '%s' "dc-table-diff-verifier-run-$suffix"
  printf -v "tag_$1" '%s' "run-$suffix"
}
in_clone() {  # in_clone NAME COMMAND...: the command in clone NAME with that clone's own project and tag
  local name=$1 project tag
  shift
  project=project_$name tag=tag_$name
  ( cd "$work/$name" && COMPOSE_PROJECT_NAME=${!project} TDV_IMAGE_TAG=${!tag} TDV_RUN_OWNER=$(printf '%032d' "$$") "$@" )
}
build() { in_clone "$1" bash scripts/build_images.sh > "$work/build-$1-$2.log" 2>&1; }
build_under() {  # build_under CLONE TAG-OWNER: CLONE builds under TAG-OWNER's tag, as every clone did with the shared :local tag
  # (compose directly: scripts/build_images.sh skips a tag that already exists, which is the point of the run tag)
  local project=project_$1 tag=tag_$2 tree
  tree=$(git -C "$work/$1" rev-parse 'HEAD^{tree}')
  ( cd "$work/$1" && COMPOSE_PROJECT_NAME=${!project} TDV_IMAGE_TAG=${!tag} TDV_TREE=$tree \
      docker compose --profile '*' build > "$work/build-$1-under-$2.log" 2>&1 )
}
checks=0
check() {  # check NAME: the compose check of NAME's running stack; output in $work/check-N.log, status returned
  local project=project_$1 n=$((++checks)) rc
  in_clone "$1" bash scripts/docker_facts.sh "docs/evidence/raw/facts-$n" > "$work/facts-$n.log" 2>&1
  set +e
  in_clone "$1" docker exec "${!project}-dev-stack" python scripts/check_compose.py --facts "docs/evidence/raw/facts-$n" --repo . \
    > "$work/check-$n.log" 2>&1
  rc=$?
  set -e
  last=$work/check-$n.log
  return "$rc"
}
stack_up() { in_clone "$1" bash scripts/stack.sh up > "$work/up-$1.log" 2>&1; }
stack_down() {  # stack_down NAME: only that run's stack, network, volumes and tags
  local project=project_$1 tag=tag_$1
  in_clone "$1" bash scripts/stack.sh down > /dev/null 2>&1 || true
  set +e
  ( set -e; teardown_project "${!project}" "$work/$1" "$work/teardown-$1.log"; remove_run_images "${!project}" "$work/teardown-$1.log" )
  local rc=$?
  set -e
  return "$rc"
}
tags_of() { docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -F ":$1" || true; }
cleanup() {
  for name in a b; do
    [ -d "$work/$name" ] || continue
    stack_down "$name" > /dev/null 2>&1 || true
  done
  rm -rf "$work"
}
trap cleanup EXIT

# Two clones of HEAD, B one commit further (a different tree).
git clone -q --no-hardlinks "$repo" "$work/a"
git clone -q --no-hardlinks "$repo" "$work/b"
echo "two-clone test" >> "$work/b/docs/v0.1.1.md"
git -C "$work/b" -c user.name=test -c user.email=test@example.invalid commit -q -am "test: a second commit, so the tree differs"
tree_a=$(git -C "$work/a" rev-parse 'HEAD^{tree}')
tree_b=$(git -C "$work/b" rev-parse 'HEAD^{tree}')
[ "$tree_a" != "$tree_b" ] || { echo "FAIL: the two clones have the same tree" >&2; exit 1; }
new_run a
new_run b

# 0. The file renders only under a run's tag (P2-2): a bare `docker compose` command cannot build or reuse a shared tag.
rendered=$work/render.log
if ( cd "$repo" && env -u TDV_IMAGE_TAG docker compose --profile '*' config > "$rendered" 2>&1 ); then
  fail "compose.yaml renders without TDV_IMAGE_TAG"
elif grep -q "TDV_IMAGE_TAG" "$rendered"; then
  pass "compose.yaml refuses to render without TDV_IMAGE_TAG"
else
  fail "the render failed, but not for the missing tag: $(tail -n 3 "$rendered" | tr '\n' ';')"
fi
if ( cd "$repo" && TDV_IMAGE_TAG=render-only docker compose --profile '*' config > "$rendered" 2>&1 ); then pass "compose.yaml renders with a render-only tag"; else fail "a render-only tag does not render"; fi

# 1. A builds and runs; B builds while A runs; both tag sets exist; each image carries its own clone's tree.
build a 1
stack_up a
build b 1
label() { docker image inspect -f '{{index .Config.Labels "jobs.tree"}}' "dc-table-diff-verifier-dev:$1"; }
if [ "$(label "$tag_a")" = "$tree_a" ] && [ "$(label "$tag_b")" = "$tree_b" ] && [ "$(tags_of "$tag_a" | wc -l)" = 3 ] && [ "$(tags_of "$tag_b" | wc -l)" = 3 ]; then
  pass "both clones' images exist at once, each tagged for its own run and labelled with its own tree"
else
  fail "the images of the two clones: $(tags_of "$tag_a" | tr '\n' ' ') / $(tags_of "$tag_b" | tr '\n' ' ')"
fi
if check a; then pass "A's stack passes the compose check after B built beside it"; else fail "A's check failed: $(tail -n 5 "$last" | tr '\n' ';')"; fi
stack_down a
if [ -z "$(tags_of "$tag_a")" ] && [ "$(tags_of "$tag_b" | wc -l)" = 3 ]; then pass "A's teardown removed A's tags and left B's"; else fail "tags after A's teardown: $(tags_of "$tag_a") / $(tags_of "$tag_b")"; fi
stack_up b
if check b; then pass "B's stack passes the compose check (its images survived A's teardown)"; else fail "B's check failed: $(tail -n 5 "$last" | tr '\n' ';')"; fi
stack_down b
if [ -z "$(tags_of "$tag_b")" ]; then pass "B's teardown removed B's tags"; else fail "B's tags left: $(tags_of "$tag_b")"; fi

# 2. Negative control: B builds under A's tag while A's stack runs.
new_run a
build a 2
stack_up a
old_id=$(docker image inspect -f '{{.Id}}' "dc-table-diff-verifier-dev:$tag_a")
build_under b a
if [ "$(label "$tag_a")" = "$tree_b" ]; then pass "B's build under A's tag retagged A's tag to B's tree"; else fail "A's tag was not retagged to B's tree: $(label "$tag_a")"; fi
if check a; then
  fail "A's check passed although another clone retagged A's images"
elif grep -q "FAIL stale_image_tree" "$last"; then
  pass "negative control: a clone that builds under another run's tag fails that run's check with stale_image_tree"
else
  fail "A's check failed, but not for stale_image_tree: $(tail -n 5 "$last" | tr '\n' ';')"
fi
stack_down a
# the image A built, left untagged by B's build: removed by ID only when no tag of any clone points at it (a shared ID is another run's)
if [ -z "$(docker image inspect -f '{{join .RepoTags ","}}' "$old_id" 2> /dev/null || true)" ]; then docker rmi "$old_id" > /dev/null 2>&1 || true; fi
if [ -z "$(tags_of "$tag_a")" ]; then pass "the control's tags are removed"; else fail "control tags left: $(tags_of "$tag_a")"; fi

[ "$failures" = 0 ] || { echo "test_run_tagged_images: $failures failure(s)" >&2; exit 1; }
echo "test_run_tagged_images: passed"
