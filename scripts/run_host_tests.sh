#!/usr/bin/env bash
# The host-side tests, one after another, stopping at the first failure (make test-host runs this under
# one run_exclusive preflight that budgets everything these scripts start).
set -euo pipefail
shopt -s inherit_errexit

cd "$(dirname "$0")/.."
for script in test_run_exclusive test_errexit test_teardown test_scratch test_run_project test_control_targets test_check_stack \
    test_evidence_files test_commit_order test_oracle_isolation test_tracked_files test_repeat_pytest test_check_readme test_credentials test_settings_universe test_run_tagged_images; do
  bash "tests/infra/$script.sh"
done
