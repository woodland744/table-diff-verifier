#!/usr/bin/env bash
# The credential policy as the other services see it (KTD2), on a live stack of this run project:
#   - the oracle sees no secret: no secrets volume, no PG variable, no passfile, no *.pw file anywhere;
#   - dev and postgres see exactly the two login passwords and nothing else in /secrets;
#   - no password value (and no POSTGRES_PASSWORD variable) appears in `docker inspect` of any container of the project,
#     in the rendered compose configuration, or in the postgres container's log.
# Controls: the same probes on a planted leak (a value placed in a container's environment, a file under the oracle's
# tree) must fail. Runs on the host in test-host, under a run project (scripts/stack.sh refuses any other).
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
project=${COMPOSE_PROJECT_NAME:?run through scripts/run_project.sh}
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }

cleanup() { bash "$repo/scripts/stack.sh" down > /dev/null 2>&1 || true; }
trap cleanup EXIT
bash "$repo/scripts/stack.sh" up > /dev/null

dev="$project-dev-stack"
oracle="$project-oracle-stack"
postgres=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=postgres")

oracle_view=$(docker exec "$oracle" sh -c 'ls /secrets 2>&1; env | grep -iE "^PG|PASSWORD" || true; find / -xdev \( -name "*.pw" -o -name "pgpass" \) 2>/dev/null || true')
case "$oracle_view" in
  *"No such file"*) ;;
  *) fail "the oracle has a /secrets"; ;;
esac
leftover=${oracle_view#*No such file or directory}
[ -z "$(printf '%s' "$leftover" | tr -d '[:space:]')" ] && pass "the oracle sees no secret volume, no PG variable, no passfile" \
  || fail "the oracle sees: $(printf '%s' "$leftover" | wc -c) bytes of unexpected output"

dev_names=$(docker exec "$dev" ls /secrets)
pg_names=$(docker exec "$postgres" ls /secrets)
expected=$'diff_reader.pw\nfixture_loader.pw'
[ "$dev_names" = "$expected" ] && [ "$pg_names" = "$expected" ] && pass "dev and postgres see exactly the two login passwords" \
  || fail "the secrets volume does not hold exactly the two login passwords for dev and postgres"

loader_pw=$(docker exec "$dev" cat /secrets/fixture_loader.pw)
reader_pw=$(docker exec "$dev" cat /secrets/diff_reader.pw)
inspect_all=$(docker inspect $(docker ps -aq --filter "label=com.docker.compose.project=$project"))
config=$(docker compose --project-directory "$repo" -f "$repo/compose.yaml" --profile '*' config)
pg_log=$(docker logs "$postgres" 2>&1)

leaks() {  # leaks TEXT: how many of the two passwords and the variable name occur in TEXT
  local text=$1 count=0
  [[ "$text" != *"$loader_pw"* ]] || count=$((count + 1))
  [[ "$text" != *"$reader_pw"* ]] || count=$((count + 1))
  [[ "$text" != *POSTGRES_PASSWORD* ]] || count=$((count + 1))
  echo "$count"
}
for view in inspect_all config pg_log; do
  [ "$(leaks "${!view}")" = 0 ] && pass "no password value or POSTGRES_PASSWORD in $view" || fail "a secret appears in $view"
done

# controls: a leak must be seen
[ "$(leaks "$inspect_all ENV=$loader_pw")" = 1 ] && pass "control: a login password in an inspect is seen" || fail "control: a leaked password was not seen"
[ "$(leaks "$config
      POSTGRES_PASSWORD: x")" = 1 ] && pass "control: POSTGRES_PASSWORD in a config is seen" || fail "control: a leaked variable was not seen"
docker exec "$oracle" sh -c 'echo planted > /tmp/x.pw'
planted=$(docker exec "$oracle" sh -c 'find / -xdev -name "*.pw" 2>/dev/null || true')
[ -n "$planted" ] && pass "control: a planted *.pw file in the oracle is found by the probe" || fail "control: the probe missed a planted file"

[ "$failures" -eq 0 ] || exit 1
echo "test_credentials: passed"
