#!/usr/bin/env bash
# Collect Docker facts on the host, where the Docker CLI is (dev has no Docker socket).
# Writes a new facts directory for scripts/check_compose.py and scripts/evidence.py:
#   compose.json, negative/<reason>.json, host.json, containers.json, processes.jsonl, images.json,
#   baseline.txt (the container identities scripts/stack.sh recorded at stack start, when present)
# containers.json covers every running jobs.team=dc container (the track budget is shared)
# plus any container of this compose project, labelled or not.
# Usage: bash scripts/docker_facts.sh OUT_DIR   (OUT_DIR must not exist yet)
set -euo pipefail
# Command substitutions keep set -e; a function called from if, &&, || or ! does not, so such
# calls go through ( set -e; ... ) with the status read outside the condition.
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
out=${1:?usage: docker_facts.sh OUT_DIR}
project=${COMPOSE_PROJECT_NAME:-dc-table-diff-verifier}
export UID GID="${GID:-$(id -g)}"

if [ -e "$out" ]; then
  echo "docker_facts: $out already exists; refusing to overwrite" >&2
  exit 2
fi
mkdir -p "$out/negative"

compose() { docker compose --project-directory "$repo" -f "$repo/compose.yaml" "$@"; }
# Control characters are dropped; backslash and quote are escaped.
json_str() { printf '"%s"' "$(printf '%s' "$1" | tr -d '\000-\037' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"; }

compose --profile '*' config --format json > "$out/compose.json"
for overlay in "$repo"/tests/infra/negative/*.yaml; do
  compose -f "$overlay" --profile '*' config --format json > "$out/negative/$(basename "$overlay" .yaml).json"
done

# Every fact is read into a variable first: a failing command substitution inside an argument
# does not stop the script even under set -e, so it would record an empty fact (or a clean tree).
porcelain=$(git -C "$repo" status --porcelain)
dirty=false
[ -z "$porcelain" ] || dirty=true
commit=$(git -C "$repo" rev-parse HEAD)
tree=$(git -C "$repo" rev-parse 'HEAD^{tree}')
docker_version=$(docker version --format '{{.Server.Version}}')
compose_version=$(docker compose version --short)
collected_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
host_uid=$(id -u)
host_gid=$(id -g)
# The JSON strings too are assigned first: a substitution inside printf's arguments is not checked.
repo_json=$(json_str "$repo")
collected_json=$(json_str "$collected_at")
commit_json=$(json_str "$commit")
tree_json=$(json_str "$tree")
docker_json=$(json_str "$docker_version")
compose_json=$(json_str "$compose_version")
project_json=$(json_str "$project")
{
  printf '{"uid": %d, "gid": %d, "repo_root": %s, ' "$host_uid" "$host_gid" "$repo_json"
  printf '"collected_at": %s, ' "$collected_json"
  printf '"git_commit": %s, "git_tree": %s, "git_dirty": %s, ' "$commit_json" "$tree_json" "$dirty"
  printf '"docker_version": %s, ' "$docker_json"
  printf '"compose_version": %s, ' "$compose_json"
  printf '"compose_project": %s}\n' "$project_json"
} > "$out/host.json"

images=$(compose --profile '*' config --images | sort -u)
# shellcheck disable=SC2086
docker image inspect $images > "$out/images.json"

# The container identity baseline recorded by scripts/stack.sh up (workspace rule).
if [ -f "$repo/docs/evidence/raw/.stack-baseline-$project" ]; then
  cp "$repo/docs/evidence/raw/.stack-baseline-$project" "$out/baseline.txt"
fi
ids=$( { docker ps -q --no-trunc --filter label=jobs.team=dc
         docker ps -q --no-trunc --filter "label=com.docker.compose.project=$project"; } | sort -u)
if [ -z "$ids" ]; then
  echo '[]' > "$out/containers.json"
  : > "$out/processes.jsonl"
  exit 0
fi
# shellcheck disable=SC2086
docker inspect $ids > "$out/containers.json"

# Field 22 of /proc/<pid>/stat (after the parenthesised name): when the process started; empty when it is gone.
start_time() {
  local stat rest
  stat=$(cat "/proc/$1/stat" 2>/dev/null) || return 0
  rest=${stat##*) }
  set -- $rest
  echo "${20:-}"
}

# Every process in each container's cgroup, read from the host /proc: the uid the kernel
# reports and its resident memory, plus the kernel-enforced limits and memory.events
# (max = the limit was hit, oom/oom_kill = the OOM killer ran). A pid that is gone by the time
# it is read is skipped.
: > "$out/processes.jsonl"
for id in $ids; do
  service=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$id")
  cg=$(ls -d /sys/fs/cgroup/system.slice/docker-"$id".scope 2>/dev/null || ls -d /sys/fs/cgroup/docker/"$id")
  procs=""
  while read -r pid; do
    status=$(cat "/proc/$pid/status" 2>/dev/null) || continue
    name=$(printf '%s\n' "$status" | sed -n 's/^Name:[[:space:]]*//p')
    uid=$(printf '%s\n' "$status" | awk '/^Uid:/ {print $2}')
    rss=$(printf '%s\n' "$status" | awk '/^VmRSS:/ {print $2}')
    [ -n "$uid" ] || continue
    # The exec bootstrap lasts milliseconds: the same process (same start time) 200 ms later is a container process that
    # named itself, not the bootstrap, and `persisted` says so. Every other process is read once.
    persisted=false
    if [ "$name" = "runc:[2:INIT]" ]; then
      first=$(start_time "$pid")
      sleep 0.2
      [ -n "$first" ] && [ "$(start_time "$pid")" = "$first" ] && persisted=true
    fi
    procs+="${procs:+, }{\"pid\": $pid, \"name\": $(json_str "$name"), \"uid\": $uid, \"rss_kb\": ${rss:-0}, \"persisted\": $persisted}"
  done < "$cg/cgroup.procs"
  events=$(awk '$1 == "max" || $1 == "oom" || $1 == "oom_kill" {printf "%s\"%s\": %s", (n++ ? ", " : ""), $1, $2}' "$cg/memory.events")
  memory_max=$(cat "$cg/memory.max")
  memory_current=$(cat "$cg/memory.current")
  cpu_max=$(cat "$cg/cpu.max")
  printf '{"service": %s, "container_id": %s, "memory_max": %s, "memory_current": %s, "cpu_max": %s, "memory_events": {%s}, "procs": [%s]}\n' \
    "$(json_str "$service")" "$(json_str "$id")" "$(json_str "$memory_max")" \
    "$memory_current" "$(json_str "$cpu_max")" "$events" "$procs" >> "$out/processes.jsonl"
done
