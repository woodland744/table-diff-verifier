"""The replay (U5, R17): it equals every hand-written expectation, uses only the standard library, and fails when an error
is planted, in the expectation or in itself."""

import ast
import copy
import csv
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "oracle"))
import replay  # noqa: E402

EXPECTED = REPO / "tests" / "expected"
CASES = REPO / "fixtures" / "cases"


def planted(tmp_path):
    """A private copy of the expectations and the cases, to plant errors in."""
    expected, cases = tmp_path / "expected", tmp_path / "cases"
    shutil.copytree(EXPECTED, expected)
    shutil.copytree(CASES, cases)
    return expected, cases


def test_the_replay_reproduces_every_hand_written_expectation():
    problems, count = replay.run(str(EXPECTED), str(CASES))
    assert (problems, count) == ([], 332)


def test_the_replay_imports_only_the_standard_library():
    tree = ast.parse((REPO / "oracle" / "replay.py").read_text("utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names == {"csv", "datetime", "decimal", "json", "math", "os", "sys", "uuid"}
    assert not names & set(sys.modules) - set(sys.stdlib_module_names) - {"replay"}


def rewrite_tsv(path, case, field, value):
    rows = list(csv.reader(path.read_text("utf-8").splitlines(), delimiter="\t"))
    column = rows[0].index(field)
    for row in rows[1:]:
        if row[0] == case:
            row[column] = value
    path.write_text("\n".join("\t".join(r) for r in rows) + "\n", "utf-8")


@pytest.mark.parametrize(("case", "field", "value"), [
    ("matrix-int4-value-changed", "changed_rows", "2"),
    ("matrix-int4-value-changed", "columns", "v=2"),
    ("matrix-text-key-duplicate-before", "dup_rows_before", "3"),
    ("matrix-text-key-duplicate-before", "exit", "1"),
    ("matrix-bytea-key-null-key-after", "null_after", "0"),
    ("matrix-retype-int4-to-int8-equal", "schema_retyped", ""),
    ("matrix-unsupported-jsonb", "not_compared", ""),
])
def test_a_wrong_matrix_line_fails_the_replay_naming_the_case_and_the_field(tmp_path, case, field, value):
    expected, cases = planted(tmp_path)
    rewrite_tsv(expected / "matrix.tsv", case, field, value)
    problems, _ = replay.run(str(expected), str(cases))
    assert problems == [f"{case}: {field} differs"]


@pytest.mark.parametrize(("case", "change"), [
    ("hand-float-nan-and-negative-zero", lambda r: r["rows"].update(unchanged=5)),
    ("hand-text-case-insensitive-keys", lambda r: r["examples"]["changed"].update(n=[["A"]])),
    ("streaming-retro-correction-fct-booking", lambda r: r["changed"].update(property_region=1)),
    ("hand-composite-key", lambda r: r["examples"].update(null_key_before=[])),
])
def test_a_wrong_expected_json_fails_the_replay(tmp_path, case, change):
    expected, cases = planted(tmp_path)
    path = cases / case / "expected.json"
    document = json.loads(path.read_bytes())
    change(document["result"])
    path.write_text(json.dumps(document), "utf-8")
    problems, _ = replay.run(str(expected), str(cases))
    assert problems and all(p.startswith(f"{case}: ") for p in problems) and len(problems) <= 2


def test_a_case_without_an_expectation_and_an_expectation_without_a_case_are_both_reported(tmp_path):
    expected, cases = planted(tmp_path)
    (cases / "hand-composite-key" / "expected.json").unlink()
    shutil.copytree(cases / "hand-composite-key", cases / "hand-extra-case")
    (cases / "hand-extra-case" / "case.json").write_text((cases / "hand-composite-key" / "case.json").read_text("utf-8").replace(
        '"hand-composite-key"', '"hand-extra-case"'), "utf-8")
    rows = (expected / "matrix.tsv").read_text("utf-8").splitlines()
    (expected / "matrix.tsv").write_text("\n".join(rows + [rows[1].replace(rows[1].split("\t")[0], "matrix-ghost")]) + "\n", "utf-8")
    problems, _ = replay.run(str(expected), str(cases))
    assert sorted(problems) == ["hand-composite-key: has no expectation", "hand-extra-case: has no expectation",
                                "matrix-ghost: matrix line without a case"]


def test_a_case_with_both_a_matrix_line_and_an_expected_json_is_reported(tmp_path):
    expected, cases = planted(tmp_path)
    shutil.copy(cases / "hand-composite-key" / "expected.json", cases / "matrix-int4-identical" / "expected.json")
    problems, _ = replay.run(str(expected), str(cases))
    assert problems == ["matrix-int4-identical: has both a matrix line and an expected.json"]


def one(case_name):
    return replay.replay(json.loads((CASES / case_name / "case.json").read_bytes()))


def test_the_replays_own_rules_on_the_traps_of_the_rules_document():
    assert one("hand-numeric-scale-and-row-order")["outcome"] == "identical"                      # 1.0 = 1.00
    assert one("hand-float-nan-and-negative-zero")["changed"] == {"f": 1}                         # NaN = NaN, -0 = 0
    assert one("hand-char-padding-and-trailing-spaces")["changed"] == {"c": 0, "t": 1, "vc": 1}   # char pads, text does not
    assert one("hand-text-case-insensitive-collation")["changed"] == {"v": 1}                     # bytes, not the collation
    assert one("hand-timestamptz-one-instant-in-two-zones")["changed"] == {"t": 1}                # instants
    assert one("hand-timestamp-as-written")["changed"] == {"t": 1}                                # as written


def test_a_planted_error_in_the_replay_itself_changes_its_answer(monkeypatch):
    """The replay is not self-confirming: neutralise one of its rules and the expectation no longer agrees."""
    monkeypatch.setattr(replay, "canon", lambda family, value: value)
    problems, _ = replay.run(str(EXPECTED), str(CASES))
    assert any(p.startswith("hand-char-padding-and-trailing-spaces") for p in problems)


def test_rendering_follows_postgresql_text_output():
    import datetime
    import decimal
    import uuid

    r = replay.render
    assert r("integer", 5) == "5" and r("numeric", decimal.Decimal("1.50")) == "1.50" and r("boolean", True) == "t"
    assert r("float", -0.0) == "-0" and r("float", 0.1) == "0.1" and r("float", float("nan")) == "NaN"
    assert r("date", datetime.date(2026, 1, 2)) == "2026-01-02"
    assert r("timestamp", datetime.datetime(2026, 1, 2, 3, 4, 5, 500000)) == "2026-01-02 03:04:05.5"
    aware = datetime.datetime(2026, 1, 2, 8, 34, 5, tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    assert r("timestamptz", aware) == "2026-01-02 03:04:05+00" and r("bytea", b"\x00\xff") == "\\x00ff"
    assert r("uuid", uuid.UUID(int=1)) == "00000000-0000-0000-0000-000000000001" and r("text", None) is None
