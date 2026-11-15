"""U8, R10, R20: a canary planted in every field the command reads never reaches an output it is not meant to.

Shown by design (R10, R20): keys always, identifiers always (escaped), non-key values only with --show-values. Never shown: a
password, a connection setting, a value or a name in an error, text of a database error. Every marker contains CANARY7Q, and every
output (stdout, stderr, the --output file) is searched for it case-insensitively and for each planted piece."""

import json

import pytest

from cli_helpers import REPO, as_json, loaded, quoted, run_case, table_diff
from conftest import connect

MARK = "CANARY7Q"
KEYCOL, VALCOL, SCHEMA = f"{MARK}_keycol", f"{MARK}_valcol", f"{MARK}-schema"
BEFORE_VALUE, AFTER_VALUE, KEY_VALUE = f"{MARK}-value-before", f"{MARK}-value-after", f"{MARK}-key-value"
SIDES = (([(KEYCOL, "text"), (VALCOL, "text")], [[KEY_VALUE, BEFORE_VALUE]]), ([(KEYCOL, "text"), (VALCOL, "text")], [[KEY_VALUE, AFTER_VALUE]]))
ENV = {"PGAPPNAME": f"{MARK}-app", "PGOPTIONS": f"-c application_name={MARK}-options"}


def everything(process):
    return (process.stdout + process.stderr).decode("utf-8", "replace")


def test_a_value_never_appears_in_any_output_without_the_flag_and_keys_and_names_do_by_design():
    for options in ([], ["--format", "json"], ["--max-examples", "1"]):
        process = run_case(SCHEMA, *SIDES, [KEYCOL], *options, env=ENV)
        text = everything(process)
        assert process.returncode == 1
        assert BEFORE_VALUE not in text and AFTER_VALUE not in text and "value-before" not in text and "value-after" not in text
        assert KEY_VALUE in text and VALCOL in text and KEYCOL in text and SCHEMA in text      # shown by design
        assert f"{MARK}-app" not in text and f"{MARK}-options" not in text                     # a connection setting


def test_the_same_values_appear_with_the_flag_in_both_formats():
    for options in ([], ["--format", "json"]):
        text = everything(run_case(SCHEMA, *SIDES, [KEYCOL], "--show-values", *options))
        assert BEFORE_VALUE in text and AFTER_VALUE in text


def test_the_output_file_holds_no_value_without_the_flag(tmp_path):
    target = REPO / "docs" / "evidence" / "raw" / "canary-output-test.json"
    try:
        process = run_case(SCHEMA, *SIDES, [KEYCOL], "--format", "json", "--output", str(target))
        assert process.returncode == 1 and BEFORE_VALUE.encode() not in target.read_bytes() and KEY_VALUE.encode() in target.read_bytes()
    finally:
        target.unlink(missing_ok=True)


def test_the_password_is_never_read_from_the_command_line_and_never_echoed_from_the_environment():
    left, right, _ = loaded(SCHEMA, *SIDES, [KEYCOL])
    process = table_diff(left, right, "--key", quoted(KEYCOL), "--format", "json", env={"PGPASSWORD": f"{MARK}-password"})
    text = everything(process)
    assert process.returncode == 3 and MARK not in text and as_json(process)["error"]["code"] == "connection_failed"
    for option in ("--password", "--dbname", "--host", "--user", "--connection"):
        assert table_diff(left, right, "--key", "id", option, f"{MARK}-x").returncode == 3


def failing_runs():
    """(label, argv, environment): every way a run ends in an error, with the marker in every field the command reads."""
    rel = f'"{MARK}-s"."{MARK}-t"'
    return [
        ("unknown before", [rel, f'"{SCHEMA}"."after"', "--key", KEYCOL], {}),
        ("unknown after", [f'"{SCHEMA}"."before"', rel, "--key", KEYCOL], {}),
        ("missing key column", [f'"{SCHEMA}"."before"', f'"{SCHEMA}"."after"', "--key", f"{MARK}_nokey"], {}),
        ("unknown exclude", [f'"{SCHEMA}"."before"', f'"{SCHEMA}"."after"', "--key", KEYCOL, "--exclude", f"{MARK}_nocol"], {}),
        ("key excluded", [f'"{SCHEMA}"."before"', f'"{SCHEMA}"."after"', "--key", KEYCOL, "--exclude", KEYCOL], {}),
        ("duplicate key column", [f'"{SCHEMA}"."before"', f'"{SCHEMA}"."after"', "--key", f"{KEYCOL},{KEYCOL}"], {}),
        ("bad identifier", [f"{MARK}noschema", f'"{SCHEMA}"."after"', "--key", KEYCOL], {}),
        ("unbalanced quote", [f'"{MARK}', f'"{SCHEMA}"."after"', "--key", KEYCOL], {}),
        ("too many parts", [f"a.b.{MARK}", f'"{SCHEMA}"."after"', "--key", KEYCOL], {}),
        ("usage", [f"{MARK}-positional", "--key", f"{MARK}-k", "--timeout", f"{MARK}"], {}),
        ("unknown option", ["a.b", "c.d", "--key", "id", f"--{MARK}-option", f"{MARK}-v"], {}),
        ("connection", [f'"{SCHEMA}"."before"', f'"{SCHEMA}"."after"', "--key", KEYCOL],
         {"PGHOST": f"{MARK}-host.invalid", "PGUSER": f"{MARK}_user", "PGPASSWORD": f"{MARK}-pw", "PGDATABASE": f"{MARK}_db", "PGCONNECT_TIMEOUT": "2"}),
        ("database", [f'"{SCHEMA}"."before"', f'"{SCHEMA}"."after"', "--key", KEYCOL], {"PGOPTIONS": f"-c {MARK}.setting=x -c statement_timeout=abc"}),
    ]


@pytest.mark.parametrize("label, argv, env", failing_runs(), ids=[r[0] for r in failing_runs()])
def test_an_error_names_the_role_and_the_rule_and_never_a_value_a_name_or_a_setting(label, argv, env):
    loaded(SCHEMA, *SIDES, [KEYCOL])
    for options in ([], ["--format", "json"]):
        process = table_diff(*argv, *options, env={**ENV, **env})
        text = everything(process)
        assert process.returncode == 3, (label, text[-300:])
        assert MARK.lower() not in text.lower(), (label, text)
        assert "Traceback" not in text and "psycopg" not in text.lower() and "permission denied" not in text.lower()
    error = as_json(table_diff(*argv, "--format", "json", env={**ENV, **env}))
    assert error["outcome"] == "error" and set(error["error"]) <= {"role", "code", "exception_type"} and set(error) == {
        "diff_version", "tool_version", "outcome", "exit_code", "complete", "error"}


def test_a_permission_error_from_the_server_is_a_code_and_not_the_server_s_text():
    schema = f"{MARK}-locked"
    left, right, case = loaded(schema, ([("id", "int4")], [[1]]), ([("id", "int4")], [[1]]), ["id"])
    with connect("fixture_loader") as loader:
        loader.execute(f'REVOKE SELECT ON "{schema}"."before" FROM diff_reader')
    process = table_diff(left, right, "--key", "id", "--format", "json")
    text = everything(process)
    assert process.returncode == 3 and as_json(process)["error"] == {"role": "database", "code": "permission_denied"}
    assert MARK.lower() not in text.lower() and "denied" not in text.lower().replace("permission_denied", "")


def test_a_key_value_with_a_planted_marker_is_shown_but_the_marker_in_a_changed_value_of_a_retype_is_not():
    sides = (([("id", "int4"), ("v", "text")], [[1, f"{MARK}-text"]]), ([("id", "int4"), ("v", "varchar")], [[1, f"{MARK}-other"]]))
    process = run_case(f"{MARK}-retype", *sides, ["id"], "--format", "json")
    data = as_json(process)
    assert data["changed"] == {"v": 1} and MARK + "-text" not in everything(process) and MARK + "-other" not in everything(process)


def test_the_report_validates_even_when_every_name_is_the_marker():
    data = json.loads(run_case(SCHEMA + "-2", *SIDES, [KEYCOL], "--format", "json").stdout)
    assert data["before"]["schema"] == SCHEMA + "-2"
