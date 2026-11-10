#!/usr/bin/env bash
# M2 mutation controls: each mutation, made in a scratch clone of HEAD, must make its guarding test fail at the assertion
# under test (scripts/controls.sh). Run it through `make controls M=m2`.
# Usage: bash scripts/m2_controls.sh FACTS_DIR   (the facts the compose tests read)
set -euo pipefail
shopt -s inherit_errexit
cd "$(dirname "$0")/.."
facts=${1:?usage: m2_controls.sh FACTS_DIR}
# shellcheck source=scripts/controls.sh
source scripts/controls.sh
controls_setup m2-controls
compose_env=("TDV_FACTS=/workspace/$facts")
CE=tests/test_cases_engine.py
TSVLINE='assert {k: got[k] for k in got} == {k: want[k] for k in got}'
EQUALS='assert record == json.loads((CASES / name / "expected.json").read_bytes())["result"]'

# The engine: each mutation breaks one rule of docs/comparison-rules.md, and the engine's equality with the hand-written
# expectation (a database stack from the mutated clone) must fail at its own assertion. Three mutations (duplicates paired,
# a one-side duplicate paired on the other side, null keys paired) make rows of a side fall out of the partition of section 1,
# and the engine's own structural guard raises before any comparison with an expectation: that guard is the assertion
# under test for them.
db_control collation-not-forced src/table_diff/compare.py \
  "return sql.SQL('({l} COLLATE \"C\" IS DISTINCT FROM {r} COLLATE \"C\")').format(l=left, r=right)" \
  "return sql.SQL('({l} IS DISTINCT FROM {r})').format(l=left, r=right)" \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[hand-text-case-insensitive-collation]" \
  "$EQUALS"

db_control key-collation-not-forced src/table_diff/compare.py \
  "            return sql.SQL('{} COLLATE \"C\"').format(column)" \
  "            return column" \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[hand-text-case-insensitive-keys]" \
  "$EQUALS"

db_control duplicates-paired src/table_diff/compare.py \
  "FROM {side} s WHERE n = 1 AND NOT EXISTS (SELECT 1 FROM {dup} d WHERE {match})\")" \
  "FROM {side} s WHERE NOT EXISTS (SELECT 1 FROM {dup} d WHERE {match})\")" \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-int4-key-duplicate-before]" \
  'raise EngineError("engine", "partition_mismatch")'

db_control one-side-duplicate-paired-on-the-other-side src/table_diff/compare.py \
  ' AND NOT EXISTS (SELECT 1 FROM {dup} d WHERE {match})").format(' \
  ' AND true").format(' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-int4-key-duplicate-before]" \
  'raise EngineError("engine", "partition_mismatch")'

db_control null-keys-paired src/table_diff/compare.py \
  '        return join([sql.SQL("{} IS NOT NULL").format(sql.Identifier(n)) for n in self.key], " AND ")' \
  '        return join([sql.SQL("({} IS NOT NULL OR true)").format(sql.Identifier(n)) for n in self.key], " AND ")' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-int4-key-null-key-before]" \
  'raise EngineError("engine", "partition_mismatch")'

db_control unchanged-miscounted src/table_diff/compare.py \
  '        "unchanged": paired - changed_rows,' \
  '        "unchanged": paired,' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-int4-value-changed]" \
  'assert rows["paired"] == rows["unchanged"] + rows["changed"]'

db_control duplicate-key-not-reported src/table_diff/compare.py \
  '        if counts["duplicate_keys"][side]:
            items.append({"code": "duplicate_key", "side": side})' \
  '        if False:
            items.append({"code": "duplicate_key", "side": side})' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-int4-key-duplicate-before]" \
  "$TSVLINE"

db_control retype-compared-as-text src/table_diff/rules.py \
  '        return "numeric"
    return "text" if fb in TEXT_FAMILIES else "plain"' \
  '        return "text"
    return "text" if fb in TEXT_FAMILIES else "plain"' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-retype-int4-to-numeric12_2-equal]" \
  'raise EngineError("database", "database_error") from None'

db_control values-compared-as-text src/table_diff/compare.py \
  '        return sql.SQL("({l} IS DISTINCT FROM {r})").format(l=left, r=right)' \
  '        return sql.SQL("({l}::text IS DISTINCT FROM {r}::text)").format(l=left, r=right)' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[hand-numeric-scale-and-row-order]" \
  "$EQUALS"

db_control unsupported-type-compared src/table_diff/rules.py \
  'FAMILIES = {"int2": "integer",' \
  'FAMILIES = {"jsonb": "plain", "int2": "integer",' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[hand-jsonb-not-compared]" \
  "$EQUALS"

db_control a-borrowed-type-name-trusted src/table_diff/rules.py \
  '    if column.type_schema != BUILTIN_SCHEMA or column.type_kind != "b":' \
  '    if False:' \
  tests/test_catalog.py::test_a_user_type_that_borrows_a_builtin_name_is_not_the_builtin \
  'assert column.type_name == "text" and column.type_schema == probe and rules.family_of(column) is None'

db_control join-drops-unpaired-rows src/table_diff/compare.py \
  'FROM clean_b b FULL OUTER JOIN clean_a a ON {on}' \
  'FROM clean_b b INNER JOIN clean_a a ON {on}' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[matrix-int4-key-only-before]" \
  'raise EngineError("engine", "partition_mismatch")'

db_control snapshot-not-repeatable-read src/table_diff/compare.py \
  'BEGIN = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"' \
  'BEGIN = "BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY"' \
  tests/test_compare.py::test_rows_committed_by_another_session_between_the_engines_statements_are_not_seen \
  'assert record["rows"]["after"] == 2 and record["rows"]["only_after"] == 0 and record["outcome"] == "identical"'

db_control timeout-treated-as-identical src/table_diff/compare.py \
  '    items = [reason if isinstance(reason, dict) else {"code": reason} for reason in reasons]' \
  '    items = []' \
  tests/test_compare.py::test_ae6_a_comparison_over_its_time_limit_is_incomplete_with_the_time_out_reason_and_no_final_counts \
  'assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("incomplete", 2, False, True)'

db_control deadline-applied-per-statement src/table_diff/compare.py \
  '        left = self.deadline - time.monotonic()' \
  '        left = self.timeout' \
  tests/test_compare.py::test_the_deadline_is_for_the_whole_run_not_for_each_statement \
  'assert compare.compare(reader, before, after, ["id"], timeout=1.0, _hooks={"statement": slow_statements})["timed_out"] is True'

db_control key-order-matters src/table_diff/rules.py \
  '    key = sorted(key)' \
  '    key = list(key)' \
  "tests/test_cases_engine.py::test_the_order_the_key_is_declared_in_does_not_change_the_result[hand-composite-key]" \
  'assert compare.compare(reader, before, after, case["key"], case.get("exclude") or ()) == base'

db_control examples-ordered-by-text-not-by-key src/table_diff/compare.py \
  '        return join([ident(prefix, i) for i in range(count)])' \
  '        return join([sql.SQL("{}::text").format(ident(prefix, i)) for i in range(count)])' \
  tests/test_compare.py::test_twenty_thousand_rows_with_a_known_set_of_differences_are_counted_exactly \
  'assert record["examples"]["only_before"] == [["19991"], ["19992"]] and record["examples"]["changed"]["v"] == [["1000"], ["2000"]]'

control string-built-sql src/table_diff/compare.py \
  '            return sql.SQL("{}::numeric").format(column)' \
  '            return sql.SQL(f"{column.string}::numeric")' \
  tests/test_no_string_built_sql.py::test_no_module_that_talks_to_the_database_builds_sql_from_strings \
  'assert violations(tree) == [], path.name' "${compose_env[@]}"

db_control relation-name-in-an-error src/table_diff/catalog.py \
  '        raise EngineError(role, "relation_not_found")' \
  '        raise EngineError(role, "relation_not_found" + name)' \
  tests/test_catalog.py::test_anything_else_is_not_found_without_naming_the_input \
  'assert (caught.value.role, caught.value.code) == ("before", "relation_not_found") and name not in str(caught.value)'

db_control a-key-can-be-excluded src/table_diff/rules.py \
  '        if name in key:
            raise EngineError("exclude", "key_column")' \
  '        if False:
            raise EngineError("exclude", "key_column")' \
  "tests/test_compare.py::test_bad_inputs_are_errors_naming_the_role_and_the_rule[key5-exclude5-exclude-key_column]" \
  'with connect("diff_reader") as reader, pytest.raises(EngineError) as caught:'

# Review round 2 (decision 0006): what diff_reader reads is not always what the relation holds
SNAP='assert (record["outcome"], record["complete"]) == ("identical", True), record'
db_control snapshot-taken-before-the-locks src/table_diff/compare.py \
  '        self.connection.execute(BEGIN)
        if not relations:' \
  '        self.connection.execute(BEGIN)
        self.connection.execute("SELECT 1")
        if not relations:' \
  tests/test_consistency.py::test_a_truncate_and_reload_that_commits_while_the_engine_waits_is_seen_as_the_state_it_made \
  "$SNAP"

db_control lock-wait-not-bounded-by-the-deadline src/table_diff/compare.py \
  'sql.Literal("".join((str(self.remaining_ms()), "ms")))' \
  'sql.Literal("600000ms")' \
  tests/test_consistency.py::test_a_lock_that_is_not_released_before_the_deadline_is_a_time_out_not_an_error_and_never_identical \
  'assert not self.is_alive()'

db_control validation-skipped src/table_diff/compare.py \
  '        session.validate(relations)' \
  '        pass' \
  "tests/test_consistency.py::test_a_materialized_view_refreshed_during_the_run_is_detected_and_nothing_is_reported_as_final[vm]" \
  'assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("incomplete", 2, False, False)'

db_control row-security-left-on src/table_diff/compare.py \
  '"row_security": "off",' \
  '"row_security": "on",' \
  tests/test_consistency.py::test_a_select_policy_that_hides_rows_is_refused_not_read_as_a_smaller_table \
  'with pytest.raises(EngineError) as caught:'

db_control row-security-error-reported-as-a-privilege src/table_diff/compare.py \
  'catalog.has_row_security(connection, session.oids)' \
  'False' \
  tests/test_consistency.py::test_forced_row_level_security_is_refused_too \
  'assert (caught.value.role, caught.value.code) == ("database", "row_security")'

db_control search-path-left-to-the-role src/table_diff/compare.py \
  '"search_path": "pg_catalog, pg_temp",' \
  '"application_name": "tdv",' \
  tests/test_consistency.py::test_an_operator_in_the_roles_search_path_cannot_redefine_equality \
  'record = compare.compare(shadowed, before, after, ["id"])'

db_control counts-dropped-when-the-examples-time-out src/table_diff/compare.py \
  '            examples, timed_out = None, True' \
  '            return unfinished_record(classes, ["timed_out"], True), classes, relations' \
  tests/test_consistency.py::test_counts_that_already_prove_a_difference_survive_a_time_out_in_the_examples \
  'assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("different", 1, False, True)'

db_control examples-read-by-more-than-one-statement src/table_diff/compare.py \
  '        for row in session.run(statement, [cap] * branches, label="examples"):' \
  '        for row in session.run(statement, [cap] * branches, label="examples") + session.run(statement, [cap] * branches, label="examples"):' \
  tests/test_consistency.py::test_the_examples_of_every_kind_come_from_one_statement_and_nothing_is_run_for_a_kind_with_no_rows \
  'assert labels == ["totals", "totals", "counts", "examples"]'

db_control surrogate-reaches-the-parser src/table_diff/identifiers.py \
  '    if SURROGATE.search(text):' \
  '    if False:' \
  "tests/test_identifiers.py::test_a_lone_surrogate_is_a_bad_character_not_an_encoding_error[56575-parse_column]" \
  'reader(text)'

control bootstrap-name-alone-is-trusted scripts/check_compose.py \
  '    return proc["name"] == "runc:[2:INIT]" and proc.get("persisted") is False' \
  '    return proc["name"] == "runc:[2:INIT]"' \
  tests/infra/test_check_compose.py::test_a_process_that_only_carries_the_bootstrap_name_is_a_root_process \
  'assert result.returncode == 1 and "FAIL container_user_mismatch" in result.stdout and "pid 11 (" in result.stdout' "${compose_env[@]}"

control nothing-checked-when-every-process-is-set-aside scripts/check_compose.py \
  '        if not checked:' \
  '        if False:' \
  tests/infra/test_check_compose.py::test_a_container_whose_every_process_is_set_aside_has_nothing_checked_and_fails \
  'assert result.returncode == 1' "${compose_env[@]}"

clone_control later-edit-not-checked tests/infra/test_commit_order.sh \
  '    [ "$listed" = yes ] || echo "commit $short edits' \
  '    [ "$listed" = yes ] || true "commit $short edits' \
  'FAIL: control: an unlisted edit was not found' \
  bash tests/infra/test_commit_order.sh

control rules-row-reclassified docs/comparison-rules.md \
  '**prevented**: `row_security = off` makes PostgreSQL raise 42501' \
  '**stated limit**: `row_security = off` makes PostgreSQL raise 42501' \
  tests/test_rules_section7.py::test_every_row_of_section_7_has_its_pinned_status_and_every_claimed_check_names_a_test_that_exists \
  'assert problems(DOC.read_bytes().decode("utf-8"), EXPECTED) == ([], [], [])'

# Review round 3 (decision 0007): the read closure
CHANGED='assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record'
# The inheritance tree is found twice (the closure's edges, and the engine's own locks listed at validation): the control removes
# both, because either alone still detects a child attached under a partition.
mutate src/table_diff/catalog.py \
  '        found.append(oid)' \
  '        pass'
db_control closure-omits-the-inheritance-tree src/table_diff/catalog.py \
  '    SELECT i.inhparent, i.inhrelid FROM pg_catalog.pg_inherits i
  ), members(oid) AS (' \
  '    SELECT i.inhparent, i.inhrelid FROM pg_catalog.pg_inherits i WHERE false
  ), members(oid) AS (' \
  tests/test_closure.py::test_a_partition_of_a_partition_attached_after_the_snapshot_is_detected \
  "$CHANGED"

db_control view-definition-not-fingerprinted src/table_diff/catalog.py \
  "(SELECT pg_catalog.md5(pg_catalog.string_agg(r.oid::pg_catalog.text || ':' || r.ev_action::pg_catalog.text, ',' ORDER BY r.oid))
            FROM pg_catalog.pg_rewrite r WHERE r.ev_class = c.oid)," \
  "(SELECT NULL::pg_catalog.text)," \
  "tests/test_closure.py::test_the_fingerprint_of_the_closure_changes_with_each_kind_of_change[view-redefined]" \
  'assert found is not None and closure_of("v") != before'

db_control opaque-rule-removed src/table_diff/compare.py \
  '        if opaque:' \
  '        if False:' \
  tests/test_closure.py::test_views_over_functions_that_read_tables_are_incomplete_and_never_identical_after_a_truncate \
  'assert sorted(record["not_compared"], key=repr) == sorted('

db_control materialized-view-not-locked-by-name src/table_diff/compare.py \
  '        session.hold({"before": relation_before.closure.members, "after": relation_after.closure.members},
                     inputs={relation_before.oid, relation_after.oid})' \
  '        pass' \
  tests/test_closure.py::test_every_member_of_the_closure_is_locked_when_the_data_statements_start \
  'assert seen["members"] == ["c", "m", "p", "p1", "p11", "t", "v1", "v2", "v3"] and seen["unlocked"] == []'

db_control row-security-read-from-the-message src/table_diff/catalog.py \
  'bool_or(relrowsecurity OR relforcerowsecurity)' \
  'bool_or(false)' \
  tests/test_closure.py::test_row_security_is_recognised_from_the_catalog \
  'assert catalog.has_row_security(reader, [oids["guarded"]]) is True'

db_control section-7-names-a-test-that-does-not-exist docs/comparison-rules.md \
  '`tests/test_closure.py::test_ordinary_relations_stay_complete`' \
  '`tests/test_closure.py::test_ordinary_relations_stay_completely`' \
  tests/test_rules_section7.py::test_every_row_of_section_7_has_its_pinned_status_and_every_claimed_check_names_a_test_that_exists \
  'assert problems(DOC.read_bytes().decode("utf-8"), EXPECTED) == ([], [], [])'

clone_control case-data-edit-not-checked tests/infra/test_commit_order.sh \
  $' \':(glob)fixtures/cases/*/case.json\'' \
  '' \
  'FAIL: control: an unlisted edit of case.json after the engine was not found' \
  bash tests/infra/test_commit_order.sh

# Review round 4 (decision 0007 items 11 to 18): known-good lists, validation under the locks
OPAQUE_ASSERT='assert classes(record) == sorted(expected), (name, classes(record))'
db_control stable-functions-trusted src/table_diff/catalog.py \
  "                WHEN p.provolatile = 'i' THEN NULL" \
  "                WHEN p.provolatile IN ('i', 's') THEN NULL" \
  "tests/test_trust.py::test_a_view_that_reaches_anything_not_known_to_be_transparent_is_incomplete[to_regclass]" \
  "$OPAQUE_ASSERT"

db_control relations-named-by-the-rule-not-checked src/table_diff/catalog.py \
  "':relid ([0-9]+)'" \
  "':relidx ([0-9]+)'" \
  "tests/test_trust.py::test_a_view_that_reaches_anything_not_known_to_be_transparent_is_incomplete[pg_class]" \
  'assert record["complete"] is False and record["rows"] is None'

db_control rule-shape-not-guarded src/table_diff/catalog.py \
  'WHERE n_func <> f_func OR n_op <> f_op OR n_agg <> f_agg OR n_win <> f_win OR unknown_field' \
  'WHERE n_func <> f_func OR n_op <> f_op OR n_agg <> f_agg OR n_win <> f_win' \
  "tests/test_trust.py::test_a_view_that_reaches_anything_not_known_to_be_transparent_is_incomplete[range frame]" \
  'assert record["complete"] is False and record["rows"] is None'

db_control an-audited-function-dropped-from-the-list src/table_diff/catalog.py \
  '    "now()": "s",
' \
  '' \
  "tests/test_trust.py::test_ordinary_views_with_builtins_stay_complete[now and the date family]" \
  'assert record["not_compared"] == [] and record["complete"] is True and record["rows"] is not None, (name, record["not_compared"])'

db_control validation-after-the-release src/table_diff/compare.py \
  '        with psycopg.connect(self.connection.info.dsn, autocommit=True) as second:
            if (catalog.unrecorded_locks(second, pid, relations) or catalog.missing_locks(second, pid, relations)
                    or not catalog.unchanged(second, relations)):' \
  '        self.finish()
        time.sleep(0.5)
        with psycopg.connect(self.connection.info.dsn, autocommit=True) as second:
            if catalog.unrecorded_locks(second, pid, relations) or not catalog.unchanged(second, relations):' \
  tests/test_trust.py::test_an_attach_in_the_window_and_a_detach_queued_behind_the_engine_cannot_restore_the_recorded_state \
  'assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record'

db_control index-locks-reported-as-data src/table_diff/catalog.py \
  '        if oid in recorded or kind in ("i", "I", "t"):' \
  '        if oid in recorded:' \
  tests/test_trust.py::test_the_locks_of_a_backend_are_reported_when_no_recorded_closure_holds_them_and_indexes_toast_and_catalogs_are_not \
  'assert catalog.unrecorded_locks(second, pid, recorded_y) == [x]'

db_control catalog-locks-reported-as-data src/table_diff/catalog.py \
  '        if namespace is not None and (namespace == "information_schema" or namespace.startswith("pg_")):' \
  '        if False:' \
  tests/test_trust.py::test_the_locks_of_a_backend_are_reported_when_no_recorded_closure_holds_them_and_indexes_toast_and_catalogs_are_not \
  'assert catalog.unrecorded_locks(second, pid, recorded_y) == [x]'

db_control a-data-table-read-but-not-recorded-is-ignored src/table_diff/catalog.py \
  '        found.append(oid)' \
  '        pass' \
  tests/test_trust.py::test_the_locks_of_a_backend_are_reported_when_no_recorded_closure_holds_them_and_indexes_toast_and_catalogs_are_not \
  'assert catalog.unrecorded_locks(second, pid, recorded_y) == [x]'

db_control a-member-the-role-cannot-lock-is-an-error src/table_diff/compare.py \
  '                except psycopg.errors.InsufficientPrivilege:
                    if member.oid in inputs:
                        raise
                    raise NotLockable(' \
  '                except psycopg.errors.NotNullViolation:
                    if member.oid in inputs:
                        raise
                    raise NotLockable(' \
  tests/test_trust.py::test_a_materialized_view_the_role_cannot_select_is_not_lockable_and_the_run_is_incomplete_not_an_error \
  'record = run("vm", "cref")'

db_control columns-not-fingerprinted src/table_diff/catalog.py \
  "         (SELECT pg_catalog.md5(pg_catalog.string_agg(a.attnum::pg_catalog.text || ':' || a.attname::pg_catalog.text || ':'
                                                       || a.atttypid::pg_catalog.text || ':' || a.atttypmod::pg_catalog.text, ',' ORDER BY a.attnum))
            FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped)" \
  "         (SELECT NULL::pg_catalog.text)" \
  tests/test_trust.py::test_the_fingerprint_includes_the_columns_so_a_rename_swap_on_a_materialized_view_changes_it \
  'assert closure() != before'

# The replay: each planted rule error must make it disagree with a hand-written expectation
control replay-ignores-char-padding oracle/replay.py \
  '        return value.rstrip(" ")
    return value' \
  '        return value
    return value' \
  tests/test_replay.py::test_the_replay_reproduces_every_hand_written_expectation \
  'assert (problems, count) == ([], 332)' "${compose_env[@]}"

control replay-nan-unequal oracle/replay.py \
  '        return ("nan",) if math.isnan(value) else value + 0.0          # -0.0 + 0.0 is 0.0: they are equal' \
  '        return value' \
  tests/test_replay.py::test_the_replay_reproduces_every_hand_written_expectation \
  'assert (problems, count) == ([], 332)' "${compose_env[@]}"

control replay-pairs-duplicates oracle/replay.py \
  '    bclean = {k: g[0] for k, g in bgroups.items() if len(g) == 1}' \
  '    bclean = {k: g[0] for k, g in bgroups.items()}' \
  tests/test_replay.py::test_the_replay_reproduces_every_hand_written_expectation \
  'assert (problems, count) == ([], 332)' "${compose_env[@]}"

# The expectations: a planted error in a hand-written expected diff must fail the replay and the engine
control expected-count-changed fixtures/cases/hand-composite-key/expected.json \
  '"paired": 2, "only_before": 1, "only_after": 1,' \
  '"paired": 3, "only_before": 1, "only_after": 1,' \
  tests/test_replay.py::test_the_replay_reproduces_every_hand_written_expectation \
  'assert (problems, count) == ([], 332)' "${compose_env[@]}"

db_control expected-count-changed-engine fixtures/cases/hand-composite-key/expected.json \
  '"paired": 2, "only_before": 1, "only_after": 1,' \
  '"paired": 3, "only_before": 1, "only_after": 1,' \
  "$CE::test_the_engine_equals_the_hand_written_expectation_and_loses_nothing[hand-composite-key]" \
  "$EQUALS"

# The commit order is controlled by its own test (test_commit_order.sh); here the check itself is disabled
clone_control commit-order-check-disabled tests/infra/test_commit_order.sh \
  '      [ -n "$eng" ] || continue   # engine files that do not exist yet cannot be too early' \
  '      continue' \
  'FAIL: control: an early engine file was not found' \
  bash tests/infra/test_commit_order.sh

# The evidence: statuses are pinned, and every tracked raw file is cited
control evidence-row-flipped docs/evidence/m2.md \
  '| 2 | The comparison rules, then the expectations, then the replay are committed before any engine file, and the expectations commit touches no `src/` file | **passed** |' \
  '| 2 | The comparison rules, then the expectations, then the replay are committed before any engine file, and the expectations commit touches no `src/` file | **failed** |' \
  tests/test_evidence_m2.py::test_every_row_of_the_exit_check_table_has_its_pinned_status \
  'assert mismatches(DOC.read_bytes().decode("utf-8"), EXPECTED) == []' "${compose_env[@]}"

clone_control evidence-leaves-a-tracked-raw-file-uncited docs/evidence/m2.md \
  '`m2-commit-order.txt` (first commit' \
  'm2-commit-order.txt (first commit' \
  'FAIL: tracked raw files that docs/evidence/m2.md does not cite' \
  bash tests/infra/test_evidence_files.sh

# Review round 5 (decision 0008): the types a view's rule reaches, the fail-closed lock check, the input privilege
TYPE_REFUSED='assert (record["outcome"], record["exit"], record["complete"], record["rows"], record["examples"]) == ("incomplete", 2, False, None, None), record'
db_control vartype-not-a-root src/table_diff/catalog.py \
  "':([A-Za-z_]*(?:type|typeid)) ([0-9]+)'" \
  "':([A-Za-z_]*(?:consttype|resulttype|typeid)) ([0-9]+)'" \
  tests/test_types.py::test_an_enum_shown_as_text_by_a_view_is_opaque_and_a_label_rename_in_the_window_cannot_give_identical \
  "$TYPE_REFUSED"

db_control containers-not-resolved src/table_diff/catalog.py \
  '      ) AS c(child) WHERE c.child <> 0' \
  '      ) AS c(child) WHERE false' \
  "tests/test_types.py::test_a_type_that_hides_an_opaque_type_in_a_container_is_opaque[composite with an enum]" \
  "$TYPE_REFUSED"

db_control reg-types-not-matched-by-oid src/table_diff/catalog.py \
  "    SELECT 'reg_type' FROM reached r WHERE r.oid IN (SELECT oid FROM regs)" \
  "    SELECT 'reg_type' FROM reached r WHERE false" \
  tests/test_types.py::test_a_regclass_array_shown_as_text_by_a_view_is_opaque_and_renames_in_the_window_cannot_give_identical \
  "$TYPE_REFUSED"

db_control stable-type-output-trusted src/table_diff/catalog.py \
  "                          AND p.provolatile <> 'i' AND p.proname::pg_catalog.text <> ALL(%s::pg_catalog.text[]))))" \
  "                          AND false AND p.proname::pg_catalog.text <> ALL(%s::pg_catalog.text[]))))" \
  "tests/test_types.py::test_a_type_that_hides_an_opaque_type_in_a_container_is_opaque[money, whose output reads lc_monetary]" \
  "$TYPE_REFUSED"

db_control audited-type-io-widened src/table_diff/catalog.py \
  '"interval_in", "interval_out",' \
  '"interval_in", "interval_out", "cash_in", "cash_out",' \
  tests/test_types.py::test_the_pg_catalog_types_that_are_not_transparent_are_the_ones_audited \
  'assert [name for name in opaque if not name.startswith("_")] == EXPECTED_OPAQUE'

db_control lock-pid-taken-from-the-client src/table_diff/compare.py \
  '        pid = self.backend_pid()' \
  '        pid = self.connection.info.backend_pid' \
  tests/test_types.py::test_validation_that_finds_none_of_the_engines_locks_fails_closed \
  'assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record'

db_control recorded-locks-not-required src/table_diff/compare.py \
  ' or catalog.missing_locks(second, pid, relations)' \
  '' \
  tests/test_types.py::test_validation_that_finds_none_of_the_engines_locks_fails_closed \
  'assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record'

db_control missing-locks-report-nothing src/table_diff/catalog.py \
  '    return sorted(wanted - held)' \
  '    return []' \
  tests/test_types.py::test_the_locks_listed_for_a_backend_must_include_every_recorded_member \
  'assert catalog.missing_locks(second, 0, recorded) == [oid]'

db_control input-privilege-reported-as-not-lockable src/table_diff/compare.py \
  '                    if member.oid in inputs:' \
  '                    if False:' \
  tests/test_types.py::test_a_materialized_view_input_the_role_cannot_select_is_a_permission_error_like_a_table \
  'with pytest.raises(EngineError) as caught:'

# Review round 6 (decision 0009): the node allowlist, composites, the examples' savepoint, the pinned settings
db_control node-tags-not-checked src/table_diff/catalog.py \
  "      EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(r.t, '\{([A-Z_]+)', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]))" \
  "      EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(r.t, '\{([A-Z_]+)', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]) AND false)" \
  tests/test_nodes.py::test_a_closure_read_with_a_narrower_list_of_tags_or_fields_is_unparsed_and_the_audited_lists_are_not \
  'assert catalog.read_closure(reader, oid, tags=sorted(catalog.ALLOWED_TAGS - {"OPEXPR"})).opaque == ("unparsed_rule",)'

db_control node-fields-not-checked src/table_diff/catalog.py \
  "      OR EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(r.t, ':([A-Za-z_]+) ', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]))" \
  "      OR EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(r.t, ':([A-Za-z_]+) ', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]) AND false)" \
  tests/test_nodes.py::test_a_closure_read_with_a_narrower_list_of_tags_or_fields_is_unparsed_and_the_audited_lists_are_not \
  'assert catalog.read_closure(reader, oid, fields=sorted(catalog.ALLOWED_FIELDS - {"varattno"})).opaque == ("unparsed_rule",)'

db_control allowed-tag-never-exercised src/table_diff/catalog.py \
  '"BOOLEANTEST", "COERCETODOMAIN", "FIELDSELECT",' \
  '"BOOLEANTEST", "COERCETODOMAIN", "FIELDSELECT", "GROUPINGFUNC",' \
  tests/test_nodes.py::test_every_allowed_or_refused_tag_and_field_was_seen_in_the_catalog_or_the_corpus_so_the_lists_hold_no_unaudited_entry \
  'assert sorted(catalog.ALLOWED_TAGS - tags) == []'

db_control tag-neither-allowed-nor-refused src/table_diff/catalog.py \
  '"JSONBEHAVIOR", "JSONCONSTRUCTOREXPR", "JSONEXPR", "JSONFORMAT",' \
  '"JSONBEHAVIOR", "JSONCONSTRUCTOREXPR", "JSONFORMAT",' \
  tests/test_nodes.py::test_every_node_tag_and_field_the_server_emits_in_the_catalog_and_the_corpus_is_allowed_or_explicitly_refused \
  'assert sorted(tags - catalog.ALLOWED_TAGS - catalog.REFUSED_TAGS) == []'

db_control tag-without-a-reason docs/decisions/0009-m2-fail-closed-rules.md \
  '| `ROWEXPR` |' \
  '| `ROWEXPRS` |' \
  tests/test_nodes.py::test_the_decision_names_a_reason_for_every_allowed_node_tag_audited_type_and_pinned_setting_and_no_other \
  'assert sorted(table_keys(text, "## Node tags")) == sorted(catalog.ALLOWED_TAGS)'

db_control composites-not-fingerprinted src/table_diff/catalog.py \
  '    composites = tuple((row[0], row[1]) for row in connection.execute(COMPOSITES, [oid]).fetchall())' \
  '    composites = ()' \
  tests/test_shapes.py::test_an_attribute_added_to_a_composite_in_the_window_is_detected_and_the_final_state_differs \
  "$CHANGED"

db_control dropped-attributes-not-fingerprinted src/table_diff/catalog.py \
  "FROM pg_catalog.pg_attribute a WHERE a.attrelid = ty.typrelid AND a.attnum > 0), ''))" \
  "FROM pg_catalog.pg_attribute a WHERE a.attrelid = ty.typrelid AND a.attnum > 0 AND NOT a.attisdropped), ''))" \
  tests/test_shapes.py::test_an_attribute_added_and_dropped_again_in_the_window_is_detected_the_dropped_row_remains \
  "$CHANGED"

db_control row-versions-not-fingerprinted src/table_diff/catalog.py \
  "                                    || ':' || a.xmin::pg_catalog.text, ',' ORDER BY a.attnum)" \
  "                                    , ',' ORDER BY a.attnum)" \
  tests/test_shapes.py::test_an_attribute_renamed_and_renamed_back_in_the_window_is_detected_a_change_that_leaves_the_same_text_is_still_a_change \
  "$CHANGED"

db_control examples-not-in-a-savepoint src/table_diff/compare.py \
  '        connection.execute("SAVEPOINT examples")' \
  '        pass' \
  tests/test_shapes.py::test_examples_cancelled_by_the_server_keep_the_counts_that_prove_a_difference \
  'record = run("a", "b")'

db_control timezone-abbreviations-not-pinned src/table_diff/compare.py \
  '"timezone_abbreviations": "Default", ' \
  '' \
  tests/test_shapes.py::test_the_role_cannot_change_what_a_timezone_abbreviation_means \
  'assert run("tv", "tref", connection_options={"options": "-c timezone_abbreviations=India"}) == base'

db_control array-nulls-not-pinned src/table_diff/compare.py \
  '"array_nulls": "on",    # both enter the input functions of the audited types (decision 0009)' \
  '' \
  tests/test_shapes.py::test_the_role_cannot_change_how_an_array_literal_reads_null \
  'assert run("av", "aref", connection_options={"options": "-c array_nulls=off"}) == base'

# --- round 7: a partition mismatch is explained by the validation, the pinned settings and the settings audit ---------------------------------

db_control partition-mismatch-not-validated src/table_diff/compare.py \
  '            session.explain(relations)' \
  '            pass' \
  tests/test_trust.py::test_a_partition_attached_between_the_totals_and_the_counts_is_relation_changed_exit_2 \
  'record = run("p", "pref")'

db_control partition-mismatch-always-a-change src/table_diff/compare.py \
  '            session.explain(relations)' \
  '            raise Changed()' \
  tests/test_trust.py::test_a_mismatch_that_no_change_of_the_relations_explains_is_still_an_engine_error_exit_3 \
  'with pytest.raises(EngineError) as raised:'

db_control quote-all-identifiers-not-pinned src/table_diff/compare.py \
  '            "quote_all_identifiers": "off",     # changes quote_ident, an immutable pg_catalog function (decision 0009, settings audit)' \
  '' \
  tests/test_shapes.py::test_the_role_cannot_change_how_quote_ident_writes_a_name \
  'assert run("qv", "qref", connection_options={"options": "-c quote_all_identifiers=on"}) == base'

db_control gin-fuzzy-search-limit-not-pinned src/table_diff/compare.py \
  '            "gin_fuzzy_search_limit": "0"}      # a nonzero limit makes a GIN index scan return a random subset' \
  '            }' \
  tests/test_shapes.py::test_the_settings_the_engine_pins_are_exactly_these \
  'assert compare.SETTINGS == {'

db_control setting-not-audited docs/decisions/0009-m2-fail-closed-rules.md \
  '| `lc_time` |' \
  '| |' \
  tests/test_settings_audit.py::test_every_setting_a_role_can_change_is_pinned_or_audited_in_the_decision_and_no_other \
  'assert actual - pinned - set(listed) == set()'

db_control hidden-setting-not-named docs/decisions/0009-m2-fail-closed-rules.md \
  '| `seed` |' \
  '| |' \
  tests/test_settings_audit.py::test_every_setting_a_role_can_change_is_pinned_or_audited_in_the_decision_and_no_other \
  'assert HIDDEN <= set(listed), sorted(HIDDEN - set(listed))'

[ "$failures" -eq 0 ] || { echo "m2_controls: $failures control(s) did not fail as required" >&2; exit 1; }
echo "m2_controls: passed (every mutation failed its guarding test at the assertion under test)"
