#!/usr/bin/env bash
# Start the dev + oracle stack in this run's project, check it, optionally do the work INSIDE it, check it
# again, and remove it whatever happens. The compose check therefore judges the containers that did the
# work (their memory.events, process uids and identity after the work), not two idle sleepers.
#   1. stack.sh up records each container's identity;
#   2. facts are collected into FACTS_DIR and check_compose.py runs inside the running dev container;
#   3. with a command, `docker exec` runs it in the dev container (the tests of make ci);
#   4. facts are collected again into FACTS_DIR-after and checked again: a restart, an OOM kill or a
#      memory limit hit during the work shows here.
# Runs under scripts/run_project.sh, so the project is a run project (scripts/stack.sh refuses any other).
# Usage: bash scripts/check_stack.sh FACTS_DIR [COMMAND [ARGS...]]   (FACTS_DIR and FACTS_DIR-after must not exist)
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
facts=${1:?usage: check_stack.sh FACTS_DIR [COMMAND [ARGS...]]}
shift
project=${COMPOSE_PROJECT_NAME:?run through scripts/run_project.sh}
cd "$repo"

check() {  # check FACTS: collect the facts of the running stack and judge them
  bash scripts/docker_facts.sh "$1"
  docker exec "$project-dev-stack" python scripts/check_compose.py --facts "$1" --repo .
}

set +e
(
  set -e
  bash scripts/stack.sh up
  check "$facts"
  if [ "$#" -gt 0 ]; then
    docker exec "$project-dev-stack" "$@"
    check "$facts-after"
  fi
)
status=$?
set -e
bash scripts/stack.sh down
exit "$status"
