"""U8, R1, R5, R10, R11, R12, R20, KTD8: the real `table-diff` command, as a subprocess, against the database: exit codes, the
acceptance examples AE3, AE8 and AE9, precedence, usage and internal errors, connection failures, `--output`, `--max-examples`."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from cli_helpers import as_json, loaded, quoted, run_case, table_diff

REPO = Path(__file__).resolve().parents[1]
JSON = ("--format", "json")


def as_json_bytes(data):
    import json

    return json.loads(data)


def codes(process):
    data = as_json(process)
    return data["outcome"], process.returncode, data["complete"]


# --- acceptance examples through the command -----------------------------------------------------------------------------------

def test_ae3_an_integer_retype_with_equal_values_is_exit_1_with_no_value_change():
    process = run_case("cli-ae3-int", ([("id", "int4"), ("v", "int4")], [[1, 5], [2, 6]]), ([("id", "int4"), ("v", "int8")], [[1, 5], [2, 6]]),
                       ["id"], *JSON)
    data = as_json(process)
    assert (process.returncode, data["outcome"], data["complete"]) == (1, "different", True)
    assert data["schema"]["retyped"] == [{"column": "v", "before": "integer", "after": "bigint"}]
    assert data["changed"] == {"v": 0} and data["examples"]["changed"] == {"v": []}


def test_ae3_a_timestamp_to_timestamptz_retype_is_listed_not_compared_and_incomplete():
    process = run_case("cli-ae3-ts", ([("id", "int4"), ("t", "timestamp")], [[1, "2024-01-01T00:00:00"]]),
                       ([("id", "int4"), ("t", "timestamptz")], [[1, "2024-01-01T00:00:00+00:00"]]), ["id"], *JSON)
    data = as_json(process)
    assert (process.returncode, data["outcome"], data["complete"]) == (1, "different", False)
    assert {"code": "incomparable_retype", "column": "t"} in data["not_compared"]
    assert "t" not in data["changed"]


def test_ae9_a_difference_only_in_an_excluded_column_is_identical_complete_exit_0_with_the_column_listed():
    process = run_case("cli-ae9", ([("id", "int4"), ("run", "text")], [[1, "a"]]), ([("id", "int4"), ("run", "text")], [[1, "b"]]), ["id"],
                       *JSON, exclude=["run"])
    data = as_json(process)
    assert (process.returncode, data["outcome"], data["complete"], data["excluded"]) == (0, "identical", True, ["run"])


def test_ae8_a_changed_value_shows_its_key_and_column_but_not_its_values_unless_asked():
    sides = (([("id", "int4"), ("amount_minor", "int8")], [[7, 1050]]), ([("id", "int4"), ("amount_minor", "int8")], [[7, 99950]]))
    hidden = run_case("cli-ae8", *sides, ["id"], *JSON)
    data = as_json(hidden)
    assert data["examples"]["changed"] == {"amount_minor": [["7"]]} and data["values_shown"] is False
    assert b"1050" not in hidden.stdout and b"99950" not in hidden.stdout
    human = run_case("cli-ae8", *sides, ["id"])
    assert b"1050" not in human.stdout and b"99950" not in human.stdout and b'"amount_minor"' in human.stdout
    assert b"99950" in run_case("cli-ae8", *sides, ["id"], "--show-values").stdout
    shown = as_json(run_case("cli-ae8", *sides, ["id"], *JSON, "--show-values"))
    assert shown["values_shown"] is True
    assert shown["examples"]["changed_values"] == {"amount_minor": [{"key": ["7"], "before": "1050", "after": "99950"}]}


# --- precedence (KTD8) ---------------------------------------------------------------------------------------------------------

def test_a_difference_plus_a_duplicate_key_is_exit_1_and_incomplete():
    process = run_case("cli-prec-1", ([("id", "int4"), ("v", "int4")], [[1, 1], [2, 2], [2, 3]]), ([("id", "int4"), ("v", "int4")], [[1, 9], [2, 2]]),
                       ["id"], *JSON)
    assert codes(process) == ("different", 1, False)


def test_only_a_duplicate_key_is_exit_2():
    process = run_case("cli-prec-2", ([("id", "int4"), ("v", "int4")], [[1, 1], [1, 1]]), ([("id", "int4"), ("v", "int4")], [[1, 1]]),
                       ["id"], *JSON)
    assert codes(process) == ("incomplete", 2, False)


def test_an_unknown_relation_is_exit_3_whatever_else_would_be_found():
    left, right, _ = loaded("cli-prec-3", ([("id", "int4")], [[1]]), ([("id", "int4")], [[2]]), ["id"])
    process = table_diff(left, '"cli-prec-3"."nowhere"', "--key", "id", *JSON)
    data = as_json(process)
    assert (process.returncode, data["outcome"], data["error"]) == (3, "error", {"role": "after", "code": "relation_not_found"})
    assert b"nowhere" not in process.stdout + process.stderr


def test_the_worst_exit_code_wins_in_the_order_3_1_2_0():
    from table_diff import cli

    assert cli.worst([0]) == 0 and cli.worst([0, 2]) == 2 and cli.worst([2, 1]) == 1 and cli.worst([1, 2, 0, 3]) == 3 and cli.worst([0, 1]) == 1
    assert cli.worst([]) == 0
    assert [cli.worst(pair) for pair in ([3, 1], [3, 2], [3, 0], [1, 2], [1, 0], [2, 0])] == [3, 3, 3, 1, 1, 2]


# --- usage errors and internal errors map to the tool's own code ---------------------------------------------------------------

MISUSE = [[], ["only-one"], ["a", "b"], ["a", "b", "--key"], ["a.b", "c.d", "--key", "id", "--nonsense"], ["a.b", "c.d", "--key", "id", "--timeout", "x"],
          ["a.b", "c.d", "--key", "id", "--timeout", "0"], ["a.b", "c.d", "--key", "id", "--timeout", "nan"],
          ["a.b", "c.d", "--key", "id", "--max-examples", "-1"], ["a.b", "c.d", "--key", "id", "--max-examples", "1.5"],
          ["a.b", "c.d", "--key", "id", "--format", "xml"], ["a.b", "c.d", "--key", "id", "--show-values=1"],
          ["a.b", "c.d", "--ke", "id"], ["--key", "id", "a.b", "c.d", "e.f"]]


@pytest.mark.parametrize("argv", MISUSE)
def test_argparse_misuse_is_exit_3_usage_error_and_never_python_s_exit_2(argv):
    process = table_diff(*argv)
    assert process.returncode == 3, (argv, process.stderr)
    assert process.stderr.startswith(b"table-diff: error: usage: usage_error")
    assert process.stdout == b""
    for word in argv:
        if len(word) > 3:
            assert word.encode() not in process.stderr, word


def test_help_and_version_exit_0_and_say_the_exit_order():
    for flag in ("--help", "--version"):
        process = table_diff(flag)
        assert process.returncode == 0 and process.stdout
    assert b"3" in table_diff("--help").stdout


def test_a_malformed_name_is_exit_3_naming_the_argument_and_the_rule_but_not_the_text():
    for args, role, code in [(["noschema", "s.t", "--key", "id"], "before", "missing_schema"), (["s.t", 's."unbalanced', "--key", "id"], "after", "unbalanced_quote"),
                             (["s.t", "s.u", "--key", "a,,b"], "key", "empty_name"), (["s.t", "s.u", "--key", "id", "--exclude", "a.b"], "exclude", "too_many_parts")]:
        process = table_diff(*args, *JSON)
        assert as_json(process)["error"] == {"role": role, "code": code} and process.returncode == 3, args


def test_an_argument_that_is_not_utf8_is_a_usage_error_not_a_crash():
    process = table_diff(b"s.\xff\xfe", b"s.t", "--key", "id")
    assert process.returncode == 3 and b"Traceback" not in process.stderr and b"\xff" not in process.stderr


def python_main(patch, *argv):
    """The command's main() in a child where `patch` (Python source) has run first: the exit status of the real entry point."""
    program = f"import sys\nimport table_diff.cli as cli\nimport table_diff.compare as compare\n{patch}\nsys.exit(cli.main({list(argv)!r}))\n"
    return subprocess.run([sys.executable, "-c", program], capture_output=True, timeout=60, check=False)


def test_a_forced_exception_is_exit_3_internal_error_naming_the_type_only():
    process = python_main("def boom(*a, **k): raise ValueError('CANARY-INTERNAL-TEXT')\ncompare.compare = boom", '"s"."t"', '"s"."u"', "--key", "id", *JSON)
    assert process.returncode == 3, process.returncode
    data = as_json(process)
    assert data["error"] == {"role": "internal", "code": "internal_error", "exception_type": "ValueError"}
    assert b"CANARY" not in process.stdout + process.stderr and b"Traceback" not in process.stderr


def test_an_exception_while_rendering_is_exit_3_and_a_keyboard_interrupt_too():
    process = python_main("import table_diff.report as r\ndef boom(*a, **k): raise KeyError('CANARY-KEY')\nr.render_human = boom\n"
                          "compare.compare = lambda *a, **k: {}\n", '"s"."t"', '"s"."u"', "--key", "id")
    assert process.returncode == 3 and b"CANARY" not in process.stdout + process.stderr
    process = python_main("def boom(*a, **k): raise KeyboardInterrupt\ncompare.compare = boom", '"s"."t"', '"s"."u"', "--key", "id", *JSON)
    assert process.returncode == 3 and as_json(process)["error"]["code"] == "interrupted"


def test_the_module_entry_point_gives_the_same_exit_codes_as_the_shim():
    process = subprocess.run([sys.executable, "-m", "table_diff", "--key"], capture_output=True, timeout=60, check=False)
    assert process.returncode == 3


# --- connection failures -------------------------------------------------------------------------------------------------------

CONNECTION_CANARIES = {"PGHOST": "canary-host-5d1e.invalid", "PGUSER": "canary_user_5d1e", "PGPASSWORD": "canary-password-5d1e",
                       "PGDATABASE": "canary_db_5d1e", "PGPORT": "5999", "PGCONNECT_TIMEOUT": "3", "PGAPPNAME": "canary-app-5d1e"}


def test_a_connection_that_fails_is_exit_3_with_the_role_connection_and_none_of_its_settings():
    process = table_diff('"s"."t"', '"s"."u"', "--key", "id", *JSON, env=CONNECTION_CANARIES)
    assert process.returncode == 3 and as_json(process)["error"] == {"role": "connection", "code": "connection_failed"}
    assert b"5d1e" not in process.stdout + process.stderr


def test_a_wrong_password_and_an_unknown_user_on_the_real_server_echo_nothing_either():
    for env in ({"PGPASSWORD": "canary-wrong-password-77"}, {"PGUSER": "canary_nobody_77", "PGPASSWORD": "x"}, {"PGDATABASE": "canary_nodb_77"}):
        process = table_diff('"s"."t"', '"s"."u"', "--key", "id", *JSON, env=env)
        assert process.returncode == 3 and as_json(process)["error"]["code"] == "connection_failed"
        assert b"canary" not in process.stdout + process.stderr


def test_the_command_reads_the_passfile_of_diff_reader_only():
    left, right, _ = loaded("cli-passfile", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    assert table_diff(left, right, "--key", "id").returncode == 0
    process = table_diff(left, right, "--key", "id", *JSON, env={"PGUSER": "fixture_loader", "PGPASSWORD": ""})
    assert process.returncode == 3 and as_json(process)["error"]["code"] == "connection_failed"
    from table_diff import cli

    options = {o for action in cli.parser()._actions for o in action.option_strings}
    assert not [o for o in options if any(word in o for word in ("pass", "host", "user", "conn", "dbname", "port"))], sorted(options)


# --- output --------------------------------------------------------------------------------------------------------------------

def test_output_writes_the_report_atomically_to_the_file_and_nothing_to_stdout(tmp_path):
    left, right, _ = loaded("cli-output", ([("id", "int4"), ("v", "int4")], [[1, 1]]), ([("id", "int4"), ("v", "int4")], [[1, 2]]), ["id"])
    target = tmp_path / "report.json"
    process = table_diff(left, right, "--key", "id", *JSON, "--output", str(target))
    assert (process.returncode, process.stdout) == (1, b"")
    assert target.read_bytes() == table_diff(left, right, "--key", "id", *JSON).stdout
    assert [p.name for p in tmp_path.iterdir()] == ["report.json"]           # no temporary file left
    umask = os.umask(0)
    os.umask(umask)
    assert target.stat().st_mode & 0o777 == 0o666 & ~umask


def test_output_to_a_path_that_cannot_be_written_is_exit_3_naming_no_path(tmp_path):
    left, right, _ = loaded("cli-output-bad", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    process = table_diff(left, right, "--key", "id", *JSON, "--output", str(tmp_path / "missing-dir-7c2" / "r.json"))
    assert process.returncode == 3 and b"missing-dir-7c2" not in process.stdout + process.stderr
    assert b"output: write_failed" in process.stderr
    process = table_diff(left, right, "--key", "id", "--output", str(tmp_path))
    assert process.returncode == 3 and str(tmp_path).encode() not in process.stderr


def test_a_full_stdout_is_exit_3_not_a_traceback_or_exit_120():
    left, right, _ = loaded("cli-full", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    with open("/dev/full", "wb") as full:
        process = table_diff(left, right, "--key", "id", stdout=full)
    assert process.returncode == 3 and b"Traceback" not in process.stderr


def test_an_error_with_output_replaces_a_stale_report_so_ci_never_reads_an_old_verdict(tmp_path):
    target = tmp_path / "stale.json"
    target.write_bytes(b'{"outcome": "identical"}\n')
    process = table_diff('"s"."t"', '"s"."u"', "--key", "id", *JSON, "--output", str(target), env={"PGHOST": "canary-host-3b.invalid", "PGCONNECT_TIMEOUT": "2"})
    assert process.returncode == 3
    assert as_json_bytes(target.read_bytes())["outcome"] == "error"
    process = table_diff("--key", "--format=json", f"--output={target}")      # a refused command line still reaches the declared file
    assert process.returncode == 3 and as_json_bytes(target.read_bytes())["error"] == {"role": "usage", "code": "usage_error"}


# --- the human text and the examples cap ---------------------------------------------------------------------------------------

def test_a_null_key_list_cut_by_the_cap_gets_its_notice_through_the_command_and_a_whole_one_does_not():
    """P3-2 of the M3 acceptance: the engine reads cap + 1 null-key tuples, the report trims to the cap and says so; two rows with one tuple say nothing."""
    columns = [("a", "int4"), ("b", "int4"), ("v", "text")]
    cut = as_json(run_case("cli-nullkey-cut", (columns, [[None, 1, "x"], [None, 2, "x"], [None, 3, "x"]]), (columns, [[None, 1, "x"], [None, 1, "y"]]),
                           ["a", "b"], *JSON, "--max-examples", "2"))
    assert cut["rows"]["null_key_rows"] == {"before": 3, "after": 2}
    assert len(cut["examples"]["null_key_before"]) == 2 and len(cut["examples"]["null_key_after"]) == 1
    assert cut["notices"] == [{"code": "examples_truncated", "kind": "null_key_before"}]
    whole = as_json(run_case("cli-nullkey-cut", (columns, [[None, 1, "x"], [None, 2, "x"], [None, 3, "x"]]), (columns, [[None, 1, "x"], [None, 1, "y"]]),
                             ["a", "b"], *JSON, "--max-examples", "3"))
    assert len(whole["examples"]["null_key_before"]) == 3 and whole["notices"] == []


def test_max_examples_0_gives_counts_and_no_keys_in_either_format():
    sides = (([("id", "int4"), ("v", "int4")], [[1, 1], [2, 2]]), ([("id", "int4"), ("v", "int4")], [[1, 9], [3, 3]]))
    data = as_json(run_case("cli-count-only", *sides, ["id"], *JSON, "--max-examples", "0"))
    assert data["rows"]["only_before"] == 1 and data["rows"]["only_after"] == 1 and data["changed"] == {"v": 1}
    assert data["examples"]["only_before"] == [] and data["examples"]["changed"] == {"v": []}
    assert {n["code"] for n in data["notices"]} == {"examples_truncated"}
    text = run_case("cli-count-only", *sides, ["id"], "--max-examples", "0").stdout
    assert b'"1"' not in text and b"only before: 1" in text


def test_the_human_text_names_the_outcome_the_exit_code_and_what_was_not_compared():
    process = run_case("cli-human", ([("id", "int4"), ("j", "jsonb")], [[1, '{"a": 1}']]), ([("id", "int4"), ("j", "jsonb")], [[1, '{"a": 1}']]), ["id"])
    text = process.stdout.decode("utf-8")
    assert process.returncode == 2
    assert "incomplete (exit 2)" in text and "unsupported_type" in text and '"j"' in text
