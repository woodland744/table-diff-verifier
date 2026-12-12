#!/usr/bin/env bash
# M3 mutation controls: each mutation, made in a scratch clone of HEAD, must make its guarding test fail at the assertion
# under test (scripts/controls.sh). Run it through `make controls M=m3`.
# Usage: bash scripts/m3_controls.sh FACTS_DIR   (the facts the compose tests read)
set -euo pipefail
shopt -s inherit_errexit
cd "$(dirname "$0")/.."
facts=${1:?usage: m3_controls.sh FACTS_DIR}
# shellcheck source=scripts/controls.sh
source scripts/controls.sh
controls_setup m3-controls
TC=tests/test_cli.py
TR=tests/test_report.py
TK=tests/test_canary.py

# The exit order (R11, KTD8): 3, 1, 2, 0. The engine's own order of "different" and "incomplete", and the order of the command.
db_control exit-order-incomplete-before-different src/table_diff/compare.py \
  'return ("different", 1) if different else (("incomplete", 2) if items else ("identical", 0))' \
  'return ("incomplete", 2) if items else (("different", 1) if different else ("identical", 0))' \
  "$TC::test_a_difference_plus_a_duplicate_key_is_exit_1_and_incomplete" \
  'assert codes(process) == ("different", 1, False)'

db_control exit-order-swapped-in-the-command src/table_diff/cli.py \
  'ORDER = (3, 1, 2, 0)' \
  'ORDER = (3, 2, 1, 0)' \
  "$TC::test_the_worst_exit_code_wins_in_the_order_3_1_2_0" \
  'assert cli.worst([0]) == 0 and cli.worst([0, 2]) == 2'

# Python's own exit codes never escape (R11): argparse's 2 and an uncaught exception's 1
# Python's own status 2 (R11). With exit_on_error=False argparse raises ArgumentError and never calls error(); the command maps that to
# usage_error. Status 2 gets out only when three things fail at once (the parser exits on its own, calls its own error(), and the
# SystemExit it raises is not mapped), so the control makes all three mutations; each mutation alone is caught by the next control or
# by the mapping behind it.
mutate src/table_diff/cli.py \
  '            return 0 if stop.code in (0, None) else 3' \
  '            return stop.code'
mutate src/table_diff/cli.py \
  'allow_abbrev=False, exit_on_error=False)' \
  'allow_abbrev=False)'
db_control argparse-exit-2-escapes src/table_diff/cli.py \
  '    def error(self, message):
        raise UsageError' \
  '    def error(self, message):
        super().error(message)' \
  "$TC::test_argparse_misuse_is_exit_3_usage_error_and_never_python_s_exit_2[argv1]" \
  'assert process.returncode == 3, (argv, process.stderr)'

db_control argparse-error-not-mapped-to-usage-error src/table_diff/cli.py \
  '    except argparse.ArgumentError:
        raise EngineError("usage", "usage_error") from None' \
  '    except argparse.ArgumentError:
        raise' \
  "$TC::test_argparse_misuse_is_exit_3_usage_error_and_never_python_s_exit_2[argv4]" \
  'assert process.stderr.startswith(b"table-diff: error: usage: usage_error")'

db_control uncaught-exception-escapes src/table_diff/cli.py \
  '    except BaseException as error:' \
  '    except ZeroDivisionError as error:' \
  "$TC::test_a_forced_exception_is_exit_3_internal_error_naming_the_type_only" \
  'assert process.returncode == 3, process.returncode'

# Values stay hidden unless asked (R10, R20): the report drops them, and the command does not even read them
db_control values-kept-in-the-report-without-the-flag src/table_diff/report.py \
  'if examples is not None and not show_values:' \
  'if examples is not None and False:' \
  "$TR::test_values_are_dropped_unless_the_flag_is_given_even_when_the_record_holds_them" \
  'assert hidden["values_shown"] is False and "changed_values" not in hidden["examples"]'

db_control values-shown-without-the-flag src/table_diff/cli.py \
  '    show = args.show_values' \
  '    show = True' \
  "$TK::test_a_value_never_appears_in_any_output_without_the_flag_and_keys_and_names_do_by_design" \
  'assert BEFORE_VALUE not in text and AFTER_VALUE not in text'

# Escaping (R20)
db_control escaping-removed src/table_diff/report.py \
  '        elif char != " " and unicodedata.category(char)[0] in "CZ":' \
  '        elif False:' \
  "$TR::test_every_character_of_a_hostile_name_key_and_value_is_escaped_in_the_human_text" \
  'assert all(unicodedata.category(c)[0] not in "CZ" or c in " \n" for c in text)'

db_control backslash-not-doubled src/table_diff/report.py \
  '            out.append("\\\\")' \
  '            out.append(char)' \
  "$TR::test_escape_keeps_space_and_letters_and_escapes_the_backslash_so_it_can_be_read_back" \
  'assert report.escape("a\\u0041") == "a\\\\u0041"'

# The same bytes for the same inputs (R14)
db_control json-keys-not-sorted src/table_diff/report.py \
  'return json.dumps(built, sort_keys=True, ensure_ascii=True,' \
  'return json.dumps(built, sort_keys=False, ensure_ascii=True,' \
  "$TR::test_json_is_sorted_ascii_with_no_raw_control_character_and_byte_stable" \
  'assert list(json.loads(first, object_pairs_hook=lambda pairs: [k for k, _ in pairs])) == sorted(keys)'

# Errors name the role and the rule and never an input, a value or a setting (R20)
db_control connection-error-echoes-its-settings src/table_diff/cli.py \
  '    except psycopg.Error:
        raise EngineError("connection", "connection_failed") from None' \
  '    except psycopg.Error:
        sys.stderr.write(os.environ.get("PGHOST", ""))
        raise EngineError("connection", "connection_failed") from None' \
  "$TC::test_a_connection_that_fails_is_exit_3_with_the_role_connection_and_none_of_its_settings" \
  'assert b"5d1e" not in process.stdout + process.stderr'

db_control error-echoes-the-command-line src/table_diff/cli.py \
  '    sys.stderr.write(f"table-diff: error: {role}: {code}: {report.message(role, code)}\n")' \
  '    sys.stderr.write(f"table-diff: error: {role}: {code}: {report.message(role, code)} {sys.argv[1:]}\n")' \
  "$TK::test_an_error_names_the_role_and_the_rule_and_never_a_value_a_name_or_a_setting[unknown before]" \
  'assert MARK.lower() not in text.lower(), (label, text)'

# The report is returned without its schema check and with the exception text added, so the test's own assertion on the error
# object is what fails (a schema check that raised inside error_report would fail the test before it, P2-4 of the M3 review).
db_control error-report-carries-the-exception-text src/table_diff/report.py \
  '    validate(built)
    return built


def validate(built):' \
  '    if exception_type is not None:
        error["detail"] = exception_type
    return built


def validate(built):' \
  "$TR::test_the_error_report_carries_a_role_and_a_code_and_nothing_else" \
  'assert internal["error"] == {"role": "internal", "code": "internal_error", "exception_type": "ValueError"}'

# A null-key list holds distinct tuples while its count is of rows: a short list is not a cut (P2-1 of the M3 review)
db_control null-key-notice-from-the-row-count src/table_diff/report.py \
  '               if (kind in null_key_cut if kind.startswith("null_key") else len(examples[kind]) < COUNT_OF[kind](rows))]' \
  '               if len(examples[kind]) < COUNT_OF[kind](rows)]' \
  "$TR::test_null_key_examples_list_distinct_key_tuples_so_two_null_key_rows_with_one_tuple_are_not_a_cut" \
  'assert make(whole)["notices"] == []'

# The engine half of the same rule: without the extra tuple a cut null-key list cannot be told from a whole one
db_control null-key-limit-is-the-cap src/table_diff/compare.py \
  '        limits = [cap + 1 if kind.startswith("null_key") else cap for kind in kinds]' \
  '        limits = [cap for kind in kinds]' \
  "tests/test_compare.py::test_null_key_examples_hold_one_more_than_the_cap_so_the_report_can_tell_a_cut_from_a_whole_list" \
  'assert len(record["examples"]["null_key_before"]) == 3 and len(record["examples"]["null_key_after"]) == 1'
db_control null-key-cut-lost-through-the-command src/table_diff/compare.py \
  '        limits = [cap + 1 if kind.startswith("null_key") else cap for kind in kinds]' \
  '        limits = [cap for kind in kinds]' \
  "$TC::test_a_null_key_list_cut_by_the_cap_gets_its_notice_through_the_command_and_a_whole_one_does_not" \
  'assert cut["notices"] == [{"code": "examples_truncated", "kind": "null_key_before"}]'

# The command's passfile holds diff_reader only (decision 0010): the tool reading the tests' passfile would log in as fixture_loader
db_control passfile-holds-diff_reader-only src/table_diff/__main__.py \
  'from table_diff.cli import main
' \
  'import os

os.environ["PGPASSFILE"] = "/run/pgpass/pgpass"
from table_diff.cli import main
' \
  "tests/test_cli.py::test_the_command_reads_the_passfile_of_diff_reader_only" \
  'assert process.returncode == 3 and as_json(process)["error"]["code"] == "connection_failed"'

# The tested walkthrough and the README: a changed example must be found, in both directions
clone_control walkthrough-output-differs-from-its-example docs/examples/retro-correction.txt \
  'changed values per column: "amount_minor" 0,' \
  'changed values per column: "amount_minor" 1,' \
  'differs from docs/examples/retro-correction.txt' \
  bash scripts/stack_run.sh python scripts/walkthrough.py

control readme-shows-a-different-output README.md \
  'values: shown (--show-values)' \
  'values: shown' \
  tests/test_readme_examples.py::test_every_text_fence_of_the_readme_is_an_example_file_verbatim_and_every_file_is_shown \
  'assert sorted(fences) == sorted(EXAMPLES.values())'

[ "$failures" -eq 0 ] || { echo "m3_controls: $failures control(s) did not fail as required" >&2; exit 1; }
echo "m3_controls: passed (every mutation failed its guarding test at the assertion under test)"
