"""U8, R10, R14, R20, KTD9: the report v1 built from the engine's record: schema, bytes, escaping, hidden values.

Pure functions, no database: every expectation of the matrix and every fixture case is turned into a report and checked against
docs/report-format.md's schema. Characters that need escaping are built with chr(), never typed (workspace rule: the Write tool
turns escape text into raw separators)."""

import json
import re
import unicodedata
from pathlib import Path

import jsonschema
import pytest

from table_diff import report

REPO = Path(__file__).resolve().parents[1]
CASES = REPO / "fixtures" / "cases"
SCHEMA = json.loads((REPO / "src" / "table_diff" / "schemas" / "report.v1.json").read_bytes())
LS, PS, NEL, RLO, ZWSP, NBSP, ESC, DEL, BOM, PRIVATE, TAG = (chr(c) for c in (0x2028, 0x2029, 0x85, 0x202E, 0x200B, 0xA0, 0x1B, 0x7F,
                                                                       0xFEFF, 0xE000, 0xE0041))
HOSTILE = [LS, PS, NEL, RLO, ZWSP, NBSP, ESC, DEL, BOM, PRIVATE, TAG, chr(0), chr(9), chr(10), chr(13), chr(0x2066), chr(0x1680)]


def expected_results():
    for path in sorted(CASES.glob("*/expected.json")):
        data = json.loads(path.read_bytes())
        case = json.loads((path.parent / "case.json").read_bytes())
        yield data["case"], data["result"], case


def make(record, show_values=False, cap=20, key=("id",), exclude=()):
    return report.build(record, ("s", "before_t"), ("s", "after_t"), list(key), list(exclude), show_values, cap)


def a_record(**changes):
    record = {"outcome": "different", "exit": 1, "complete": True, "timed_out": False, "key": ["id"], "excluded": [],
              "schema": {"added": [], "removed": [], "retyped": [], "order_changed": False},
              "columns": {"key": ["id"], "compared": ["v"], "excluded": [], "one_side": [], "not_compared": []},
              "rows": {"before": 2, "after": 2, "paired": 2, "only_before": 0, "only_after": 0, "unchanged": 1, "changed": 1,
                       "duplicate_keys": {"before": 0, "after": 0}, "duplicate_rows": {"before": 0, "after": 0},
                       "withheld_by_other_side": {"before": 0, "after": 0}, "null_key_rows": {"before": 0, "after": 0}},
              "changed": {"v": 1}, "not_compared": [],
              "examples": {"only_before": [], "only_after": [], "duplicate_before": [], "duplicate_after": [], "null_key_before": [],
                           "null_key_after": [], "changed": {"v": [["2"]]}}}
    record.update(changes)
    return record


def test_every_case_expectation_gives_a_report_that_validates_against_the_schema_in_both_formats():
    count = 0
    for name, result, case in expected_results():
        built = make(result, key=case["key"], exclude=case.get("exclude") or ())
        jsonschema.validate(built, SCHEMA)
        text = report.render_json(built)
        assert json.loads(text) == built, name
        assert report.render_human(built).endswith("\n")
        count += 1
    assert count == len(list(CASES.glob("*/expected.json"))) > 0     # the matrix cases hold a TSV line instead (tests/expected/matrix.tsv)


def test_the_report_carries_exactly_the_engines_record_and_the_documented_extras():
    built = make(a_record())
    assert set(built) == {"diff_version", "tool_version", "outcome", "exit_code", "complete", "timed_out", "before", "after", "key",
                          "excluded", "schema", "columns", "rows", "changed", "not_compared", "examples", "notices", "values_shown"}
    assert (built["diff_version"], built["outcome"], built["exit_code"], built["values_shown"]) == (1, "different", 1, False)
    assert built["before"] == {"schema": "s", "relation": "before_t"}
    assert built["notices"] == []


def test_json_is_sorted_ascii_with_no_raw_control_character_and_byte_stable():
    record = a_record(examples={**a_record()["examples"], "changed": {"v": [[chr(0xE9) + LS + DEL + ESC + RLO]]}})
    first, second = report.render_json(make(record)), report.render_json(make(record))
    assert first == second and first.endswith("\n") and first.count("\n") == 1
    assert first.isascii()
    assert not re.search(r"[\x00-\x09\x0b-\x1f\x7f]", first)
    keys = json.loads(first)
    assert list(json.loads(first, object_pairs_hook=lambda pairs: [k for k, _ in pairs])) == sorted(keys)


@pytest.mark.parametrize("char", HOSTILE)
def test_escape_replaces_every_control_format_and_separator_character(char):
    out = report.escape("a" + char + "b")
    assert out.startswith("a") and out.endswith("b") and len(out) > 3
    assert all(unicodedata.category(c)[0] not in "CZ" or c == " " for c in out)


def test_escape_keeps_space_and_letters_and_escapes_the_backslash_so_it_can_be_read_back():
    assert report.escape("caf" + chr(0xE9) + " x") == "caf" + chr(0xE9) + " x"
    assert report.escape("a\\u0041") == "a\\\\u0041"
    assert report.escape(LS) != report.escape(PS)


def test_every_character_of_a_hostile_name_key_and_value_is_escaped_in_the_human_text():
    hostile = "".join(HOSTILE)
    record = a_record(key=[hostile], excluded=[hostile + "x"], columns={"key": [hostile], "compared": [hostile + "c"], "excluded": [],
                      "one_side": [], "not_compared": []}, changed={hostile + "c": 1},
                      examples={"only_before": [[hostile]], "only_after": [], "duplicate_before": [], "duplicate_after": [],
                                "null_key_before": [], "null_key_after": [], "changed": {hostile + "c": [[hostile]]},
                                "changed_values": {hostile + "c": [{"key": [hostile], "before": hostile, "after": hostile + "!"}]}})
    built = report.build(record, ("s" + hostile, "t" + hostile), ("s", "t"), [hostile], [hostile + "x"], True, 20)
    for text in (report.render_human(built), report.render_json(built)):
        assert all(unicodedata.category(c)[0] not in "CZ" or c in " \n" for c in text), [hex(ord(c)) for c in text if unicodedata.category(c)[0] in "CZ" and c not in " \n"]


def test_values_are_dropped_unless_the_flag_is_given_even_when_the_record_holds_them():
    values = {"v": [{"key": ["2"], "before": "SECRET-A", "after": "SECRET-B"}]}
    record = a_record(examples={**a_record()["examples"], "changed_values": values})
    hidden, shown = make(record), make(record, show_values=True)
    assert hidden["values_shown"] is False and "changed_values" not in hidden["examples"]
    for text in (report.render_json(hidden), report.render_human(hidden)):
        assert "SECRET" not in text
    assert shown["values_shown"] is True and shown["examples"]["changed_values"] == values
    assert "SECRET-A" in report.render_human(shown) and "SECRET-B" in report.render_json(shown)
    assert report.render_human(shown) != report.render_human(hidden)


def test_a_report_asked_for_values_names_them_hidden_in_the_text_only_when_they_are():
    record = a_record()
    assert "values: hidden" in report.render_human(make(record))
    assert "values: shown" in report.render_human(make(record, show_values=True))


def test_a_cap_of_zero_gives_counts_and_a_notice_for_every_list_the_cap_cut():
    record = a_record(examples={k: ([] if k != "changed" else {"v": []}) for k in a_record()["examples"]})
    built = make(record, cap=0)
    assert built["notices"] == [{"code": "examples_truncated", "kind": "changed", "column": "v"}]
    assert built["rows"]["changed"] == 1 and built["examples"]["changed"] == {"v": []}
    assert "examples_truncated" in report.render_json(built) and "cut" in report.render_human(built)


def test_a_list_shorter_than_its_count_gets_a_notice_and_a_complete_one_does_not():
    rows = {**a_record()["rows"], "only_before": 3, "before": 5}
    cut = a_record(rows=rows, examples={**a_record()["examples"], "only_before": [["1"], ["2"]]})
    assert make(cut)["notices"] == [{"code": "examples_truncated", "kind": "only_before"}]
    whole = a_record(rows=rows, examples={**a_record()["examples"], "only_before": [["1"], ["2"], ["3"]]})
    assert make(whole)["notices"] == []


def test_null_key_examples_list_distinct_key_tuples_so_two_null_key_rows_with_one_tuple_are_not_a_cut():
    """P2-1: the count is of rows, the list is of distinct tuples; a notice needs a real cut by the cap."""
    rows = {**a_record()["rows"], "before": 3, "null_key_rows": {"before": 2, "after": 0}}
    whole = a_record(rows=rows, examples={**a_record()["examples"], "null_key_before": [[None]]})
    assert make(whole)["notices"] == []
    over = a_record(rows=rows, examples={**a_record()["examples"], "null_key_before": [[None, "a"], [None, "b"]]})
    built = make(over, cap=1)
    assert built["notices"] == [{"code": "examples_truncated", "kind": "null_key_before"}]
    assert built["examples"]["null_key_before"] == [[None, "a"]]
    exact = a_record(rows=rows, examples={**a_record()["examples"], "null_key_before": [[None, "a"]]})
    assert make(exact, cap=1)["notices"] == []
    none = a_record(rows=rows, examples={**a_record()["examples"], "null_key_before": []})
    assert make(none, cap=0)["notices"] == [{"code": "examples_truncated", "kind": "null_key_before"}]


def test_an_unfinished_record_keeps_its_nulls_and_validates():
    record = {"outcome": "incomplete", "exit": 2, "complete": False, "timed_out": True, "key": None, "excluded": None, "schema": None,
              "columns": None, "rows": None, "changed": None, "not_compared": [{"code": "timed_out"}], "examples": None}
    built = report.build(record, ("s", "a"), ("s", "b"), ["k", "j"], ["x"], False, 20)
    jsonschema.validate(built, SCHEMA)
    assert built["key"] == ["j", "k"] and built["excluded"] == ["x"] and built["rows"] is None and built["notices"] == []
    assert "not computed" in report.render_human(built)


def test_a_record_that_does_not_fit_the_schema_is_refused_rather_than_written():
    broken = make(a_record())
    broken["exit_code"] = 7
    with pytest.raises(jsonschema.ValidationError):
        report.validate(broken)
    broken = make(a_record())
    broken["extra"] = 1
    with pytest.raises(jsonschema.ValidationError):
        report.validate(broken)


def test_the_error_report_carries_a_role_and_a_code_and_nothing_else():
    built = report.error_report("connection", "connection_failed")
    jsonschema.validate(built, SCHEMA)
    assert built["error"] == {"role": "connection", "code": "connection_failed"} and built["exit_code"] == 3 and built["outcome"] == "error"
    internal = report.error_report("internal", "internal_error", "ValueError")
    assert internal["error"] == {"role": "internal", "code": "internal_error", "exception_type": "ValueError"}
    jsonschema.validate(internal, SCHEMA)
    with pytest.raises(jsonschema.ValidationError):
        report.validate(report.error_report("internal", "internal_error", "not a type name; rm -rf"))


def test_every_error_the_engine_and_the_command_can_raise_has_a_fixed_message():
    for (role, code), message in report.ERROR_CODES.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]*", role) and re.fullmatch(r"[a-z][a-z0-9_]*", code)
        assert message and message.isascii() and "{" not in message
    assert report.message("key", "missing_column") == report.ERROR_CODES[("key", "missing_column")]
    assert report.message("nonsense", "whatever") == report.ERROR_CODES[("internal", "internal_error")]


def test_the_error_code_table_equals_the_one_in_the_report_format_document():
    text = (REPO / "docs" / "report-format.md").read_bytes().decode("utf-8")
    section = text.split("## Error codes", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| `([a-z_]+)` \| `([a-z_0-9]+)` \| (.+?) \|$", section, re.MULTILINE)
    assert {(r, c): m for r, c, m in rows} == report.ERROR_CODES
    assert len(rows) == len(report.ERROR_CODES)


def test_every_engine_error_in_the_source_is_in_the_table():
    import ast

    found = set()
    for path in (REPO / "src" / "table_diff").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "EngineError" and len(node.args) == 2:
                role, code = node.args
                if isinstance(code, ast.Constant):
                    found.add((role.value if isinstance(role, ast.Constant) else None, code.value))
                elif isinstance(code, ast.IfExp):       # EngineError("database", "row_security" if ... else "permission_denied")
                    found |= {(role.value, code.body.value), (role.value, code.orelse.value)}
    for role, code in found:
        if role is None:                                # a role passed as a variable: before or after
            assert ("before", code) in report.ERROR_CODES and ("after", code) in report.ERROR_CODES
        else:
            assert (role, code) in report.ERROR_CODES, (role, code)


def test_the_documented_not_compared_codes_are_the_ones_the_schema_allows():
    allowed = set(SCHEMA["$defs"]["comparison"]["properties"]["not_compared"]["items"]["properties"]["code"]["enum"])
    text = (REPO / "docs" / "report-format.md").read_bytes().decode("utf-8")
    section = text.split("## Not-compared codes", 1)[1].split("\n## ", 1)[0]
    assert set(re.findall(r"^\| `([a-z_]+)` \|", section, re.MULTILINE)) == allowed
