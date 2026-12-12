# Sourced by scripts/run_project.sh: remove one compose project and prove it is gone. `down` alone
# leaves a running one-off (`docker compose run -d`) and the network it holds, so every container
# labelled with the project is stopped first (KTD16). The caller runs it as
# `set +e; ( set -e; teardown_project ... ); rc=$?; set -e`.
teardown_project() {  # teardown_project PROJECT REPO LOG
  local project=$1 repo=$2 log=$3 ids left
  ids=$(docker ps -aq --filter "label=com.docker.compose.project=$project")
  if [ -n "$ids" ]; then
    # shellcheck disable=SC2086
    docker stop -t 10 $ids >> "$log" 2>&1
  fi
  TDV_IMAGE_TAG=${TDV_IMAGE_TAG:-render-only} docker compose --project-directory "$repo" -f "$repo/compose.yaml" -p "$project" --profile '*' \
    down -v --remove-orphans --timeout 30 >> "$log" 2>&1
  left=$(docker ps -aq --filter "label=com.docker.compose.project=$project")
  left+=$(docker network ls -q --filter "label=com.docker.compose.project=$project")
  left+=$(docker volume ls -q --filter "label=com.docker.compose.project=$project")
  if [ -n "$left" ]; then
    echo "teardown: project $project still has containers, networks or volumes" >> "$log"
    return 1
  fi
  echo "teardown: project $project has no containers, networks or volumes left" >> "$log"
}

# remove_run_images PROJECT LOG: untag the images this run project built, by exact name:tag, and nothing else. The tag is
# the project's own (run-<kind>-<stamp>-<nonce>); another clone's tags, and an image they still share, stay (decision 0011).
remove_run_images() {
  local project=$1 log=$2 base=dc-table-diff-verifier service ref
  [[ "$project" =~ ^$base-run-([a-z0-9]+-[0-9]{8}t[0-9]{6}z-[0-9a-f]{6})$ ]] || { echo "teardown: $project is not a run project" >> "$log"; return 1; }
  local tag="run-${BASH_REMATCH[1]}"
  for service in dev oracle secrets; do
    ref="$base-$service:$tag"
    if docker image inspect "$ref" > /dev/null 2>&1; then
      docker rmi "$ref" >> "$log" 2>&1
    fi
    if docker image inspect "$ref" > /dev/null 2>&1; then
      echo "teardown: image $ref is still there" >> "$log"
      return 1
    fi
  done
  echo "teardown: images tagged $tag removed" >> "$log"
}
