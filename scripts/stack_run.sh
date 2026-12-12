#!/usr/bin/env bash
# Run a command inside this run project's dev container, against its postgres: start the stack (scripts/stack.sh), run the
# command with `docker exec`, and remove the stack whatever happens. No compose check (that is scripts/check_stack.sh);
# this is for `make pytest`, `make py` and the mutation controls that need a database.
# Usage: bash scripts/stack_run.sh COMMAND [ARGS...]   (run through scripts/run_project.sh; set STACK_DIR to run the stack
# of another checkout, such as a mutated scratch clone, which is where its compose file and bind mounts come from)
set -euo pipefail
shopt -s inherit_errexit

[ "$#" -gt 0 ] || { echo "usage: stack_run.sh COMMAND [ARGS...]" >&2; exit 2; }
repo=$(cd "${STACK_DIR:-$(dirname "$0")/..}" && pwd)
project=${COMPOSE_PROJECT_NAME:?run through scripts/run_project.sh}
cd "$repo"

set +e
(
  set -e
  bash scripts/stack.sh up > /dev/null
  docker exec "$project-dev-stack" "$@"
)
status=$?
set -e
bash scripts/stack.sh down
exit "$status"
