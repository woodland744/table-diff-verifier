#!/usr/bin/env bash
# Every mutation control's OLD text must occur exactly once in its file at HEAD (as bash parses the
# script), so a refactor cannot leave a control that fails for a missing target instead of at the
# assertion under test. Pure bash: runs on the host in test-host.
set -euo pipefail
shopt -s inherit_errexit

repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$repo"
bad=0
checked=0
for script in scripts/m1_controls.sh scripts/m2_controls.sh scripts/m3_controls.sh; do
  [ -f "$script" ] || continue   # later milestones add theirs
  control() {
    local text rest count
    text=$(cat "$2"; printf x)
    text=${text%x}
    rest=${text//"$3"/}
    count=$(( (${#text} - ${#rest}) / ${#3} ))
    checked=$((checked + 1))
    if [ "$count" -ne 1 ]; then
      echo "FAIL: $script $1: the target text occurs $count times in $2" >&2
      bad=$((bad + 1))
    fi
  }
  host_control() { control "$@"; }
  clone_control() { control "$@"; }
  committed_control() { control "$@"; }
  db_control() { control "$@"; }
  run_control() { control "$@"; }
  mutate() { control mutate "$@"; }
  # the variables the scripts use in their arguments
  facts=facts compose_env=()
  body=$(sed -n '/^controls_setup/,$p' "$script" | sed '1d' | grep -v 'failures\|^echo')
  eval "$body"
done
[ "$checked" -ge 15 ] || { echo "FAIL: only $checked controls found; the parse is wrong" >&2; exit 1; }
[ "$bad" -eq 0 ] || { echo "test_control_targets: $bad stale control target(s)" >&2; exit 1; }
echo "test_control_targets: passed ($checked controls)"
