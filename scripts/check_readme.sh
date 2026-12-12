#!/usr/bin/env bash
# Run every command the README shows, verbatim, and compare its exit code with the one the README documents. A shown command
# is a line `$ COMMAND # exit N`; a `$ ` line without `# exit N`, and a README with no such line, fail. The commands run from
# the repo root with the caller's environment (make readme-check runs this in a run project of its own).
# Usage: bash scripts/check_readme.sh [README]
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/.." && pwd)
readme=${1:-$repo/README.md}
cd "$repo"
count=0
failures=0
pattern='^\$ (.+) # exit ([0-9]+)$'
while IFS= read -r line; do
  line=${line#"${line%%[![:space:]]*}"}   # a command in a Markdown code block is indented
  case $line in
    '$ '*) ;;
    *) continue ;;
  esac
  count=$((count + 1))
  if [[ ! $line =~ $pattern ]]; then
    echo "FAIL: command $count has no documented exit code: ${line:0:80}" >&2
    failures=$((failures + 1))
    continue
  fi
  command=${BASH_REMATCH[1]}
  want=${BASH_REMATCH[2]}
  set +e
  ( set -e; bash -c "$command" ) > /dev/null 2>&1 < /dev/null
  got=$?
  set -e
  if [ "$got" -eq "$want" ]; then
    echo "ok: command $count exits $got as documented"
  else
    echo "FAIL: command $count exits $got, the README documents $want: ${command:0:80}" >&2
    failures=$((failures + 1))
  fi
done < "$readme"
[ "$count" -gt 0 ] || { echo "FAIL: no command found in $readme" >&2; exit 1; }
[ "$failures" -eq 0 ] || { echo "check_readme: $failures of $count commands failed" >&2; exit 1; }
echo "check_readme: passed ($count commands)"
