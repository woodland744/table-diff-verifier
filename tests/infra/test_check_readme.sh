#!/usr/bin/env bash
# scripts/check_readme.sh on synthetic READMEs: documented exit codes pass; a wrong code, a missing code and a README with
# no command fail (an empty parse must not pass); a command that does not exist fails. Pure bash: runs on the host.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
failures=0

check() {  # check NAME EXPECT(pass|fail) TEXT
  printf '%s\n' "$3" > "$work/README.md"
  set +e
  out=$(bash "$repo/scripts/check_readme.sh" "$work/README.md" 2>&1)
  status=$?
  set -e
  if { [ "$2" = pass ] && [ "$status" -eq 0 ]; } || { [ "$2" = fail ] && [ "$status" -ne 0 ]; }; then
    echo "ok: $1"
  else
    echo "FAIL: $1 (status $status): $out" >&2
    failures=$((failures + 1))
  fi
}

check "documented exit codes pass" pass $'text\n$ exit 0 # exit 0\n$ exit 3 # exit 3\n$ sh -c "exit 1" | cat # exit 0'
check "indented commands (a Markdown code block) are run too" fail $'    $ true # exit 0\n    $ true # exit 1'
check "a wrong documented code fails" fail $'$ exit 3 # exit 1'
check "a command with no documented code fails" fail $'$ true'
check "a README with no command fails" fail $'no commands here\n    contract-impact x # exit 0'
check "a command that does not exist fails" fail $'$ no-such-command-xyz # exit 0'
check "one wrong command among right ones fails" fail $'$ true # exit 0\n$ false # exit 0'
[ "$failures" -eq 0 ] || exit 1
echo "test_check_readme: passed"
