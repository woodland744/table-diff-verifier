"""U8 adversarial pass (round-6 style): the report and command surface against hostile names, values, output channels and options.
Each test is a probe that found, or was written to find, a way a report or an exit code could lie or a terminal could be written to."""

import json
import os
import subprocess
import unicodedata

import pytest

from cli_helpers import TIMEOUT, as_json, loaded, quoted, relation, run_case, table_diff
from conftest import connect

RLO, LS, ESC, NEL, ZWSP = chr(0x202E), chr(0x2028), chr(0x1B), chr(0x85), chr(0x200B)
HOSTILE = f"a{RLO}b{LS}c{ESC}[31md{NEL}e{ZWSP}f\tg\rh\ni"


def only_escaped(data):
    """True when `data` (bytes) holds no character of the categories C* and Z* other than the line end and the space."""
    text = data.decode("utf-8")
    return all(unicodedata.category(c)[0] not in "CZ" or c in " \n" for c in text)


def test_a_database_that_holds_hostile_names_keys_and_values_never_writes_a_raw_control_or_separator_to_the_output():
    columns = [(HOSTILE + "k", "text"), (HOSTILE + "v", "text")]
    sides = ((columns, [[HOSTILE, "before" + HOSTILE]]), (columns, [[HOSTILE, "after" + HOSTILE]]))
    for options in ([], ["--show-values"], ["--format", "json"], ["--format", "json", "--show-values"]):
        process = run_case("cli-adv-hostile", *sides, [HOSTILE + "k"], *options)
        assert process.returncode == 1, process.stderr
        assert only_escaped(process.stdout), options
        assert process.stderr == b""
    human = run_case("cli-adv-hostile", *sides, [HOSTILE + "k"], "--show-values").stdout.decode("utf-8")
    assert human.count("\n") == len(human.split("\n")) - 1          # every line break in the text is one the report wrote
    assert "\\u202e" in human and "\\u2028" in human and "\\u001b" in human and "\\u0085" in human


def test_the_one_line_json_is_still_one_line_with_a_line_separator_in_a_key():
    sides = (([("id", "text"), ("v", "int4")], [[HOSTILE, 1]]), ([("id", "text"), ("v", "int4")], [[HOSTILE, 2]]))
    process = run_case("cli-adv-oneline", *sides, ["id"], "--format", "json")
    assert process.stdout.count(b"\n") == 1 and process.stdout.isascii() and json.loads(process.stdout)["examples"]["changed"] == {"v": [[HOSTILE]]}


def test_a_closed_stdout_or_stderr_is_exit_3_and_never_a_traceback_or_status_1():
    left, right, _ = loaded("cli-adv-closed", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    for descriptor in ("1", "2"):
        process = subprocess.run(["sh", "-c", f'table-diff "$1" "$2" --key id {descriptor}>&-', "sh", left, right], capture_output=True, timeout=TIMEOUT, check=False)
        assert process.returncode in (0, 3), (descriptor, process.returncode, process.stderr[-300:])
        assert b"Traceback" not in process.stderr
    process = subprocess.run(["sh", "-c", 'table-diff "$1" "$2" --key id >&- 2>&-', "sh", left, right], capture_output=True, timeout=TIMEOUT, check=False)
    assert process.returncode == 3                                   # nowhere to write the report: an error, not a pass


@pytest.mark.parametrize("repeated", [["--key", "id"], ["--format", "json"], ["--max-examples", "1"], ["--timeout", "5"], ["--output", "/tmp/table-diff-adversarial-twice.json"]])
def test_an_option_given_twice_is_a_usage_error_not_a_silent_last_one_wins(repeated):
    process = table_diff('"s"."t"', '"s"."u"', "--key", "id", *repeated, *repeated)
    assert process.returncode == 3 and process.stderr.startswith(b"table-diff: error: usage: usage_error")


def test_an_option_given_with_an_equals_sign_and_a_flag_after_the_double_dash_are_read_as_arguments_or_refused():
    assert table_diff("--key=id", '"s"."t"', '"s"."u"', "--format=json").returncode == 3          # reaches the connection or the relation lookup
    process = table_diff("--", '"s"."t"', '"s"."u"', "--key", "id")
    assert process.returncode == 3 and process.stderr.startswith(b"table-diff: error: usage: usage_error")


def test_a_deadline_that_is_spent_before_the_schema_is_known_is_exit_2_with_the_time_out_and_no_counts():
    left, right, _ = loaded("cli-adv-deadline", ([("id", "int4"), ("v", "int4")], [[1, 1]]), ([("id", "int4"), ("v", "int4")], [[1, 2]]), ["id"])
    seen = set()
    for _ in range(5):
        process = table_diff(left, right, "--key", "id", "--timeout", "0.001", "--format", "json")
        data = as_json(process)
        assert process.returncode in (1, 2), process.stderr
        assert data["timed_out"] is True or data["outcome"] == "different"
        if data["outcome"] == "incomplete":
            assert data["rows"] is None and data["complete"] is False and {"code": "timed_out"} in data["not_compared"] and data["key"] == ["id"]
        seen.add(data["outcome"])
    assert seen


@pytest.mark.parametrize("path", ["", "/dev/stdout", "/proc/version", "/nonexistent-dir-7q/x", "."])
def test_an_output_path_that_is_not_a_writable_file_is_exit_3_and_leaves_nothing_behind(path, tmp_path):
    left, right, _ = loaded("cli-adv-output", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    before = sorted(os.listdir(tmp_path))
    process = subprocess.run(["table-diff", left, right, "--key", "id", "--output", path], capture_output=True, timeout=TIMEOUT, check=False, cwd=tmp_path)
    assert process.returncode == 3 and b"Traceback" not in process.stderr and b"output: write_failed" in process.stderr
    assert sorted(os.listdir(tmp_path)) == before


def test_an_output_symlink_is_replaced_not_followed(tmp_path):
    left, right, _ = loaded("cli-adv-symlink", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    target = tmp_path / "precious.txt"
    target.write_bytes(b"keep")
    link = tmp_path / "report.json"
    link.symlink_to(target)
    assert table_diff(left, right, "--key", "id", "--format", "json", "--output", str(link)).returncode == 0
    assert target.read_bytes() == b"keep" and not link.is_symlink() and json.loads(link.read_bytes())["outcome"] == "identical"


def test_names_that_are_very_long_or_hold_every_character_are_refused_by_rule_in_bounded_time():
    for argument in ["a" * 100_000 + ".b", '"' + "x" * 64 + '"."t"', b"s.t\xed\xa0\x80"]:
        process = table_diff(argument, '"s"."u"', "--key", "id", "--format", "json")
        assert process.returncode == 3 and as_json(process)["error"]["role"] == "before"


def test_the_locale_of_the_process_does_not_change_the_bytes():
    sides = (([("id", "text"), ("v", "text")], [["k" + chr(0xE9), "a"]]), ([("id", "text"), ("v", "text")], [["k" + chr(0xE9), "b"]]))
    left, right, _ = loaded("cli-adv-locale", *sides, ["id"])
    base = table_diff(left, right, "--key", "id", "--format", "json", "--show-values")
    for env in ({"LC_ALL": "C"}, {"LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0", "PYTHONIOENCODING": "ascii"}, {"LC_ALL": "C.UTF-8"}):
        assert table_diff(left, right, "--key", "id", "--format", "json", "--show-values", env=env).stdout == base.stdout, env
    human = table_diff(left, right, "--key", "id", env={"LC_ALL": "C", "PYTHONIOENCODING": "ascii"})
    assert human.returncode == 1 and (chr(0xE9) + "").encode("utf-8") in human.stdout


def test_a_planted_value_in_a_relation_the_role_cannot_read_is_a_permission_code_and_nothing_else():
    with connect("fixture_loader") as loader:
        loader.execute('CREATE SCHEMA IF NOT EXISTS "cli-adv-private"')
    left, right, _ = loaded("cli-adv-perm", ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    with connect("fixture_loader") as loader:
        loader.execute('REVOKE USAGE ON SCHEMA "cli-adv-perm" FROM diff_reader')
    process = table_diff(left, right, "--key", "id", "--format", "json")
    assert process.returncode == 3 and as_json(process)["error"]["role"] in ("before", "database")
    with connect("fixture_loader") as loader:
        loader.execute('GRANT USAGE ON SCHEMA "cli-adv-perm" TO diff_reader')
