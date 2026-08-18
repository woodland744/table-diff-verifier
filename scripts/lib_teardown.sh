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
  docker compose --project-directory "$repo" -f "$repo/compose.yaml" -p "$project" --profile '*' \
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
