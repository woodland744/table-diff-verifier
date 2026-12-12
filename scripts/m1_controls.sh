#!/usr/bin/env bash
# M1 mutation controls: each mutation, made in a scratch clone of HEAD, must make its guarding test
# fail at the assertion under test (scripts/controls.sh). Run it through `make controls M=m1`.
# Usage: bash scripts/m1_controls.sh FACTS_DIR   (the facts the compose tests read)
set -euo pipefail
shopt -s inherit_errexit
cd "$(dirname "$0")/.."
facts=${1:?usage: m1_controls.sh FACTS_DIR}
# shellcheck source=scripts/controls.sh
source scripts/controls.sh
controls_setup m1-controls
compose_env=("TDV_FACTS=/workspace/$facts")
zeros=$(printf '0%.0s' $(seq 40))   # the parametrize id of the stale-tree case

# KTD2: the compose check, judged on the running stack
control swap-not-checked scripts/check_compose.py \
  '        elif svc.get("memswap_limit") != svc["mem_limit"]:' \
  '        elif False:' \
  tests/infra/test_check_compose.py::test_uncapped_swap_is_reported_with_its_values \
  'assert "FAIL swap_not_capped: dev memswap_limit 2684354560 != mem_limit 1342177280" in result.stdout' \
  "${compose_env[@]}"

control running-total-counts-only-this-project scripts/check_compose.py \
  '            continue  # another dc repo or project: it counts toward the track budget only' \
  '            total_cpus -= cpus; total_mib -= mem / 1024**2; continue' \
  tests/infra/test_check_compose.py::test_other_dc_repo_containers_count_toward_the_budget \
  'assert "FAIL over_budget_running: dc containers hold 3.10 CPUs and 5120 MiB" in result.stdout' \
  "${compose_env[@]}"

control budget-exclusive scripts/check_compose.py \
  '    if total_cpus > BUDGET_CPUS + 1e-9 or total_mib > BUDGET_MIB:' \
  '    if total_cpus >= BUDGET_CPUS or total_mib >= BUDGET_MIB:' \
  tests/infra/test_check_compose.py::test_other_dc_repo_containers_exactly_at_the_budget_pass \
  'assert "FAIL over_budget_running" not in result.stdout' "${compose_env[@]}"

control negative-any-reason scripts/check_compose.py \
  '        details = [d for r, d in found if r == reason]' \
  '        details = [d for r, d in found]' \
  tests/infra/test_check_compose.py::test_negative_control_failing_for_another_reason_fails_the_check \
  'assert "negative privileged: NOT rejected for privileged (got docker_socket)" in result.stdout' \
  "${compose_env[@]}"

control restart-ignored scripts/check_compose.py \
  '        if c.get("RestartCount"):' \
  '        if False:' \
  tests/infra/test_check_compose.py::test_a_restarted_container_fails_with_its_count \
  'assert f"FAIL container_restarted: {LIVE}-dev-1 restarted 2 time(s); memory.events were reset" in result.stdout' \
  "${compose_env[@]}"

control identity-ignores-started-at scripts/check_compose.py \
  '            identity = {(c["Id"], (c.get("State") or {}).get("StartedAt"), c.get("RestartCount") or 0)' \
  '            identity = {(c["Id"], baseline.get(service, (0, 0))[1], c.get("RestartCount") or 0)' \
  tests/infra/test_check_compose.py::test_the_identity_baseline_catches_a_restart_that_leaves_the_restart_count_at_zero \
  'assert "FAIL container_replaced: dev is [('"'"'" in result.stdout' \
  "${compose_env[@]}"

control tree-label-not-compared scripts/check_compose.py \
  '            if labels.get("jobs.tree") != host.get("git_tree"):' \
  '            if False:' \
  "tests/infra/test_check_compose.py::test_an_image_not_built_from_heads_tree_fails[$zeros]" \
  'assert "FAIL stale_image_tree: dev runs an image whose jobs.tree label is not HEAD'"'"'s tree hash" in result.stdout' \
  "${compose_env[@]}"

control upstream-image-judged-by-tree-label scripts/check_compose.py \
  '        if service not in built:' \
  '        if False:' \
  tests/infra/test_check_compose.py::test_the_upstream_database_image_is_not_judged_by_a_tree_label_but_a_built_image_is \
  'assert result.returncode == 0, result.stdout' \
  "${compose_env[@]}"

control exec-bootstrap-skipped-by-any-name scripts/check_compose.py \
  '    return proc["name"] == "runc:[2:INIT]" and proc.get("persisted") is False' \
  '    return True' \
  tests/infra/test_check_compose.py::test_a_process_that_only_carries_the_bootstrap_name_is_a_root_process \
  'assert result.returncode == 1 and "FAIL container_user_mismatch" in result.stdout and "pid 11 (" in result.stdout' \
  "${compose_env[@]}"

control stack-not-required scripts/check_compose.py \
  '        if len(ours.get(service, [])) != 1:' \
  '        if False:' \
  tests/infra/test_check_compose.py::test_a_stack_that_is_not_running_fails \
  'assert f"FAIL stack_not_running: {service}: 0 running container(s), expected 1" in result.stdout' \
  "${compose_env[@]}"

control no-network-service-allowed scripts/check_compose.py \
  '    if name in NO_NETWORK_SERVICES and (svc.get("network_mode") != "none" or svc.get("networks")):' \
  '    if False:' \
  "tests/infra/test_check_compose.py::test_violation_fails_with_its_reason[no_network_service-change]" \
  'assert f"FAIL {reason}:" in result.stdout' \
  "${compose_env[@]}"

control fact-negative-vacuous scripts/check_compose.py \
  '        if reason in base:' \
  '        if False:' \
  tests/infra/test_check_compose.py::test_a_fact_negative_that_the_real_facts_already_show_proves_nothing \
  'assert "negative stale_image_tree: the real facts already show stale_image_tree" in result.stdout' \
  "${compose_env[@]}"

# Text hygiene: U+2028 must be reported
control hygiene-misses-line-separator tests/test_text_hygiene.py \
  'INVISIBLE = {"Cc", "Cf", "Zl", "Zp"}' \
  'INVISIBLE = {"Cc", "Cf", "Zp"}' \
  tests/test_text_hygiene.py::test_the_check_reports_each_kind_without_echoing_the_line \
  'assert result == [("x.md", 2, code)] and canary not in repr(result)'

# The line-splitting guard must see splitlines
control guard-ignores-splitlines tests/test_no_line_splitting.py \
  'FORBIDDEN_METHODS = {"splitlines", "readlines", "read_text", "write_text"}' \
  'FORBIDDEN_METHODS = {"readlines", "read_text", "write_text"}' \
  "tests/test_no_line_splitting.py::test_the_guard_finds_each_form[text.splitlines()-expected0]" \
  'assert violations(ast.parse(source)) == expected'

# Evidence headers: a status must match whole
control status-prefix-match scripts/evidence.py \
  'STATUS = re.compile(r"(passed|failed|unavailable|pending: \S.*)\Z")' \
  'STATUS = re.compile(r"(passed|failed|unavailable|pending: \S.*)")' \
  "tests/infra/test_evidence.py::test_header_rejects_any_other_status[passed!]" \
  'assert "status must be passed, failed, unavailable or '"'"'pending: <reason>'"'"'" in result.stderr'

# errexit (host side): a substitution used as an argument, and a function called from a condition
host_control facts-substitution-as-argument scripts/docker_facts.sh \
  'porcelain=$(git -C "$repo" status --porcelain)
dirty=false
[ -z "$porcelain" ] || dirty=true' \
  'dirty=false
[ -z "$(git -C "$repo" status --porcelain)" ] || dirty=true' \
  'FAIL: docker_facts.sh recorded facts after git status failed' \
  bash tests/infra/test_errexit.sh

host_control owned-in-a-condition scripts/run_project.sh \
  '  ( set -e; owned "$project" "$token" )
  rc=$?' \
  '  owned "$project" "$token" && rc=0 || rc=$?' \
  'FAIL: run_project.sh down went on after docker ps failed' \
  bash tests/infra/test_errexit.sh

# Fixtures: a changed vendored byte, a changed generator type list, a changed matrix byte
control vendored-fixture-byte-changed fixtures/streaming/retro-correction.json \
  '"scenario": "retro-correction",' \
  '"scenario": "retro-correctioN",' \
  tests/test_fixtures.py::test_the_vendored_file_is_the_one_sources_json_records_and_no_host_path_is_recorded \
  'assert hashlib.sha256((REPO / entry["target"]).read_bytes()).hexdigest() == entry["sha256"]' \
  "${compose_env[@]}"

control generator-type-list-changed scripts/gen_matrix.py \
  '    "bool": [True, False],
' \
  '' \
  tests/test_fixtures.py::test_the_matrix_crosses_every_supported_type_with_every_kind_that_applies \
  'assert {fixture_types.split(t)[0] for t in declared} == set(fixture_types.SUPPORTED)' \
  "${compose_env[@]}"

control matrix-case-byte-changed fixtures/cases/matrix-int2-identical/case.json \
  '"case": "matrix-int2-identical",' \
  '"case": "matrix-int2-identicaL",' \
  tests/test_fixtures.py::test_the_matrix_regenerates_byte_identical_and_a_changed_type_list_is_drift \
  'assert gen_matrix.generate() == committed' \
  "${compose_env[@]}"

control streaming-conversion-changed scripts/convert_streaming.py \
  '        "covers": ["R18", "AE4"]},' \
  '        "covers": ["R18"]},' \
  tests/test_fixtures.py::test_the_streaming_cases_regenerate_byte_identical_from_the_vendored_phases \
  'assert convert_streaming.generate() == have and len(have) == 3' \
  "${compose_env[@]}"

# The loader: a value that does not read back as written is refused
db_control read-back-compares-nothing scripts/load_fixtures.py \
  '            if all(same(f, e, c) for (f, e), c in zip(decoded, candidate)):' \
  '            if True:' \
  tests/test_fixtures.py::test_the_read_back_notices_a_value_that_was_changed_after_loading \
  'with pytest.raises(load_fixtures.FixtureError) as caught:'

# The database: rights, read through a real stack started from the mutated clone (each control starts its own fresh one)
db_control diff-reader-granted-insert db/init/01-roles.sql \
  'GRANT SELECT ON TABLES TO diff_reader;' \
  'GRANT SELECT, INSERT ON TABLES TO diff_reader;' \
  tests/test_roles.py::test_diff_reader_is_refused_every_write_and_every_temporary_object_with_42501 \
  'with pytest.raises(psycopg.Error) as caught:'

db_control temporary-not-revoked db/init/01-roles.sql \
  'REVOKE TEMPORARY ON DATABASE diff FROM PUBLIC;' \
  'SELECT 1;' \
  tests/test_roles.py::test_diff_reader_has_no_temporary_privilege_on_the_database \
  "assert reader.execute(\"SELECT has_database_privilege('diff_reader', 'diff', 'TEMPORARY')\").fetchone() == (False,)"

db_control superuser-password-variable-in-dev compose.yaml \
  '    working_dir: /workspace
    environment:
      TZ: UTC' \
  '    working_dir: /workspace
    environment:
      TZ: UTC
      POSTGRES_PASSWORD: leaked' \
  tests/test_credentials.py::test_the_environment_holds_no_password_and_no_superuser_setting \
  'assert "PASSWORD" not in name.upper() or name == "PGPASSFILE", name'

db_control large-object-writers-open db/init/01-roles.sql \
  'REVOKE EXECUTE ON FUNCTION lo_create(oid), lo_creat(integer), lo_from_bytea(oid, bytea), lo_put(oid, bigint, bytea),
  lo_unlink(oid), lo_truncate(integer, integer), lo_truncate64(integer, bigint), lowrite(integer, bytea) FROM PUBLIC;' \
  'SELECT 1;' \
  tests/test_roles.py::test_diff_reader_is_refused_every_write_and_every_temporary_object_with_42501 \
  'with pytest.raises(psycopg.Error) as caught:'

db_control new-functions-executable-by-public db/init/01-roles.sql \
  'ALTER DEFAULT PRIVILEGES FOR ROLE fixture_loader REVOKE EXECUTE ON ROUTINES FROM PUBLIC;' \
  'SELECT 1;' \
  tests/test_roles.py::test_diff_reader_is_refused_every_write_and_every_temporary_object_with_42501 \
  'with pytest.raises(psycopg.Error) as caught:'

db_control wal-message-writer-open db/init/01-roles.sql \
  'REVOKE EXECUTE ON FUNCTION pg_logical_emit_message(boolean, text, text, boolean),
  pg_logical_emit_message(boolean, text, bytea, boolean) FROM PUBLIC;' \
  'SELECT 1;' \
  tests/test_roles.py::test_diff_reader_is_refused_every_write_and_every_temporary_object_with_42501 \
  'with pytest.raises(psycopg.Error) as caught:'

control healthcheck-over-the-socket compose.yaml \
  '"pg_isready", "-h", "127.0.0.1",' \
  '"pg_isready",' \
  tests/infra/test_check_compose.py::test_the_compose_file_itself_probes_tcp_for_postgres_health \
  'assert '"'"'["CMD", "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "diff"]'"'"' in text' \
  "${compose_env[@]}"

control live-secrets-rule-keyed-on-the-path scripts/check_compose.py \
  '        if mount.get("Type") == "volume" and volume_key(mount, name) == "secrets":' \
  '        if mount.get("Type") == "volume" and mount.get("Destination") == "/secrets":' \
  tests/infra/test_check_compose.py::test_a_service_that_may_not_see_the_secrets_volume_fails_wherever_it_mounts_it \
  'assert result.returncode == 1 and f"FAIL secrets_mounts: container {LIVE}-oracle-1 mounts the secrets volume outside its rights" in result.stdout' \
  "${compose_env[@]}"

db_control data-volume-mounted-in-dev compose.yaml \
  '      - .:/workspace
      - secrets:/secrets:ro' \
  '      - .:/workspace
      - secrets:/secrets:ro
      - pgdata:/pgdata:ro' \
  tests/test_credentials.py::test_dev_mounts_only_the_repo_the_secrets_volume_and_the_passfile_tmpfs \
  'assert not any("pgdata" in line for line in lines)'

db_control password-shaped-text-in-the-tree README.md \
  '    $ make down # exit 0' \
  '    $ make down # exit 0 tdvpw'"_"'0123456789abcdef0123456789abcdef0123456789abcdef' \
  tests/test_credentials.py::test_no_file_of_the_repo_tree_holds_anything_of_the_shape_of_a_login_password \
  'assert [str(p.relative_to(REPO)) for p in repo_files() if shape.search(p.read_bytes())] == []'

control duplicate-matrix-cases scripts/gen_matrix.py \
  '    changed = [rows[0]] + [[row[0], 99] for row in rows[1:]]' \
  '    changed = rows' \
  tests/test_fixtures.py::test_no_two_matrix_cases_hold_the_same_data \
  'assert content not in seen, (relative, seen[content])' \
  "${compose_env[@]}"

clone_control readme-make-down-fails README.md \
  '    $ make down # exit 0' \
  '    $ make down # exit 1' \
  'FAIL: command 3 exits 0, the README documents 1' \
  bash scripts/check_readme.sh

db_control login-roles-reach-any-database db/init/00-hba.sh \
  'host    diff  diff_reader     all       scram-sha-256' \
  'host    all   diff_reader     all       scram-sha-256' \
  tests/test_roles.py::test_a_login_role_reaches_only_the_diff_database \
  'with pytest.raises(psycopg.OperationalError) as caught:'

# The guards
clone_control stray-tracked-file-passes tests/infra/test_tracked_files.sh \
  '|\.pyc$|' \
  '|' \
  'FAIL: a lone .pyc fails' \
  bash tests/infra/test_tracked_files.sh

clone_control readme-exit-code-differs README.md \
  'python scripts/load_fixtures.py --list # exit 0' \
  'python scripts/load_fixtures.py --list # exit 1' \
  'FAIL: command 1 exits 0, the README documents 1' \
  bash scripts/check_readme.sh

clone_control readme-command-cannot-run README.md \
  'python scripts/load_fixtures.py --list # exit 0' \
  'python scripts/load_fixtures_gone.py --list # exit 0' \
  'FAIL: command 1 exits' \
  bash scripts/check_readme.sh

control dirty-tree-accepted scripts/check_compose.py \
  '    if host.get("git_dirty") is not False:' \
  '    if False:' \
  tests/infra/test_check_compose.py::test_a_dirty_working_tree_fails \
  'assert "FAIL dirty_tree: the working tree is not clean" in result.stdout, result.stdout' \
  "${compose_env[@]}"

control evidence-accepts-a-dirty-tree scripts/evidence.py \
  '    if host.get("git_dirty") is not False:' \
  '    if False:' \
  tests/infra/test_evidence.py::test_header_refuses_a_dirty_working_tree \
  'assert result.returncode == 1 and "the working tree is not clean" in result.stderr'

# The work runs inside the checked stack: the second check is part of the script
clone_control check-stack-skips-the-second-check scripts/check_stack.sh \
  '    check "$facts-after"' \
  '    true' \
  'FAIL: unexpected sequence' \
  bash tests/infra/test_check_stack.sh

# Another project's postgres container is another runner
clone_control exclusive-ignores-postgres scripts/run_exclusive.sh \
  '($3 == "dev" || $3 == "postgres")' \
  '($3 == "dev")' \
  'FAIL: expected exit 3, got 0' \
  bash tests/infra/test_run_exclusive.sh

# The evidence: statuses are pinned, and every cited raw file is tracked
control evidence-row-flipped docs/evidence/m1.md \
  '| 2 | Every compose negative control is rejected for its own reason on the running stack in total | **passed** |' \
  '| 2 | Every compose negative control is rejected for its own reason on the running stack in total | **failed** |' \
  tests/test_evidence_m1.py::test_every_row_of_the_exit_check_table_has_its_pinned_status \
  'assert mismatches(DOC.read_bytes().decode("utf-8"), EXPECTED) == []' "${compose_env[@]}"

clone_control evidence-cites-an-untracked-file docs/evidence/m1.md \
  '`m1-stack-facts-baseline.txt`' \
  '`m1-stack-facts-baseline-gone.txt`' \
  'FAIL: docs/evidence/m1.md cites a raw file that is not tracked' \
  bash tests/infra/test_evidence_files.sh

# Run-tagged images (decision 0011): the compose check judges the tag, and teardown removes the run's own tags
# (clone_control, not host_control: test_teardown.sh loads scripts/lib_teardown.sh from the clone it runs in)
control image-tag-not-compared scripts/check_compose.py \
  '            if run_image_tag(config.get("name")) is None or tag != run_image_tag(config.get("name")):' \
  '            if False:' \
  tests/infra/test_check_compose.py::test_the_interactive_project_owns_no_run_tag_so_its_built_images_fail \
  'assert "FAIL shared_image_tag:" in result.stdout' \
  "${compose_env[@]}"

clone_control run-tags-not-removed scripts/lib_teardown.sh \
  '      docker rmi "$ref" >> "$log" 2>&1' \
  '      true' \
  'FAIL: images: status' \
  bash tests/infra/test_teardown.sh

[ "$failures" -eq 0 ] || { echo "m1_controls: $failures control(s) did not fail as required" >&2; exit 1; }
echo "m1_controls: passed (every mutation failed its guarding test at the assertion under test)"
