#!/usr/bin/env bash
# Decision 0009 "Session settings audit", checked against the server as its superuser sees it: every setting that a role default,
# a database default or a connection request can set (pg_settings.context user, superuser, backend, superuser-backend) is pinned
# (the Settings table) or named in the audit table, and every name in those tables is a setting of the server. A superuser sees
# the settings that diff_reader cannot (`session_preload_libraries`, `dynamic_library_path`, `extension_control_path`, `output_plugin_libraries`), which tests/test_settings_audit.py
# cannot read. Four settings are hidden from every role (GUC_NO_SHOW_ALL) and cannot be listed by any query; they are named
# below, must be in the audit table, must exist (`current_setting` answers) and must not show in pg_settings, so the list stays
# exactly what it claims to be. Controls: a name taken out of the tables, and a name that is no setting, must be found.
# Runs on the host in test-host, under a run project (scripts/stack.sh refuses any other).
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
project=${COMPOSE_PROJECT_NAME:?run through scripts/run_project.sh}
decision="$repo/docs/decisions/0009-m2-fail-closed-rules.md"
no_show_all="default_with_oids role seed session_authorization"
failures=0
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }
pass() { echo "ok: $*"; }

cleanup() { bash "$repo/scripts/stack.sh" down > /dev/null 2>&1 || true; }
trap cleanup EXIT
bash "$repo/scripts/stack.sh" up > /dev/null

postgres=$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=postgres")
[ -n "$postgres" ] || { echo "FAIL: no postgres container in $project" >&2; exit 1; }
sql() { docker exec "$postgres" psql -U postgres -d diff -At -v ON_ERROR_STOP=1 -c "$1"; }

actual=$(sql "SELECT lower(name) FROM pg_settings WHERE context IN ('user','superuser','backend','superuser-backend') ORDER BY 1")
audited=$(awk '/^## Session settings audit/{f=1; next} /^## /{f=0} f && /^\| / && !/^\| (Category|---)/' "$decision" | awk -F'|' '{print $3}' | grep -o '`[^`]*`' | tr -d '`' | tr 'A-Z' 'a-z')
pinned=$(awk '/^## Settings$/{f=1; next} /^## /{f=0} f && /^\| `/' "$decision" | awk -F'|' '{print $2}' | grep -o '`[^`]*`' | tr -d '`' | tr 'A-Z' 'a-z')
listed=$(printf '%s\n%s\n' "$audited" "$pinned" | sort)
[ -n "$audited" ] && [ -n "$pinned" ] || { echo "FAIL: the decision tables were not read" >&2; exit 1; }

# difference NAMES-A NAMES-B: what is in A and not in B
difference() { comm -23 <(printf '%s\n' "$1" | sort -u) <(printf '%s\n' "$2" | sort -u); }

expected=$(printf '%s\n%s\n' "$actual" "$(printf '%s\n' $no_show_all)" | sort -u)
unnamed=$(difference "$actual" "$listed")
unknown=$(difference "$listed" "$expected")
[ -z "$unnamed" ] && pass "every setting a role can set is pinned or audited ($(printf '%s\n' "$actual" | wc -l) settings)" \
  || fail "settings the decision does not name: $(printf '%s ' $unnamed)"
[ -z "$unknown" ] && pass "every name in the decision tables is a setting of the server" \
  || fail "names that are not settings: $(printf '%s ' $unknown)"
for name in $no_show_all; do
  sql "SELECT current_setting('$name')" > /dev/null 2>&1 && pass "$name exists" || fail "$name is not a setting of this server"
  case " $(printf '%s ' $actual) " in *" $name "*) fail "$name is shown by pg_settings, so it is not hidden" ;; esac
  printf '%s\n' "$listed" | grep -qx "$name" || fail "$name is hidden from every role and the decision does not name it"
done

# controls: the checks above fail on a name removed from the tables and on a name that is no setting
first=$(printf '%s\n' "$audited" | head -n 1)
without=$(printf '%s\n' "$listed" | grep -vx "$first")
if printf '%s\n' "$actual" | grep -qx "$first" && [ -n "$(difference "$actual" "$without")" ]; then
  pass "control: a name removed from the tables ($first) is found"
else
  fail "control: a removed name was not found"
fi
[ -n "$(difference "$(printf '%s\nnot_a_setting\n' "$listed")" "$expected")" ] \
  && pass "control: a name that is no setting is found" || fail "control: an invented name was not found"

[ "$failures" -eq 0 ] || exit 1
echo "test_settings_universe: passed"
