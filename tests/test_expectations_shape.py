"""The hand-written expected diffs (U4): every case has exactly one, and each is coherent on its own.

Coherence is checked here without any engine or replay: the row partition of docs/comparison-rules.md section 1 must add up
in every expectation, and the outcome must follow the rule of section 4 from the expectation's own counts. A hand-written
line that breaks either is a typing error caught before it can mislead the engine's tests."""

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CASES = REPO / "fixtures" / "cases"
MATRIX = REPO / "tests" / "expected" / "matrix.tsv"
sys.path.insert(0, str(REPO / "scripts"))
import make_matrix_expected  # noqa: E402

NAMES = sorted(p.parent.name for p in CASES.glob("*/case.json"))
TSV = list(csv.DictReader(MATRIX.read_text("utf-8").splitlines(), delimiter="\t"))
JSON_CASES = sorted(p.parent.name for p in CASES.glob("*/expected.json"))
INT_FIELDS = ["exit", "rows_before", "rows_after", "paired", "only_before", "only_after", "dup_keys_before", "dup_keys_after",
              "dup_rows_before", "dup_rows_after", "withheld_before", "withheld_after", "null_before", "null_after", "unchanged",
              "changed_rows"]


def outcome_of(differs, not_compared):
    """docs/comparison-rules.md section 4."""
    if differs:
        return "different", 1
    return ("incomplete", 2) if not_compared else ("identical", 0)


def test_every_case_has_exactly_one_expectation_and_nothing_else_has_one():
    matrix = {r["case"] for r in TSV}
    assert len(matrix) == len(TSV)
    for name in NAMES:
        kind = json.loads((CASES / name / "case.json").read_bytes())["kind"]
        has_json = name in JSON_CASES
        assert (name in matrix) == (kind == "matrix") and has_json == (kind != "matrix"), name
    assert matrix == {n for n in NAMES if n.startswith("matrix-")}
    assert set(JSON_CASES) == {n for n in NAMES if not n.startswith("matrix-")}
    assert (len(TSV), len(JSON_CASES)) == (312, 20)


def test_the_tsv_is_what_the_hand_written_table_writes():
    assert MATRIX.read_text("utf-8") == "\n".join(make_matrix_expected.lines()) + "\n"


@pytest.mark.parametrize("row", TSV, ids=[r["case"] for r in TSV])
def test_a_matrix_line_is_coherent(row):
    n = {f: int(row[f]) for f in INT_FIELDS}
    assert n["rows_before"] == n["paired"] + n["only_before"] + n["dup_rows_before"] + n["withheld_before"] + n["null_before"]
    assert n["rows_after"] == n["paired"] + n["only_after"] + n["dup_rows_after"] + n["withheld_after"] + n["null_after"]
    assert n["paired"] == n["unchanged"] + n["changed_rows"]
    assert n["dup_rows_before"] >= 2 * n["dup_keys_before"] and (n["dup_keys_before"] == 0) == (n["dup_rows_before"] == 0)
    columns = dict(item.split("=") for item in row["columns"].split(",") if item)
    assert n["changed_rows"] <= sum(int(v) for v in columns.values()) and (n["changed_rows"] == 0) == (not any(int(v) for v in columns.values()))
    not_compared = [i for i in row["not_compared"].split(",") if i]
    differs = bool(row["schema_added"] or row["schema_removed"] or row["schema_retyped"] or n["only_before"] or n["only_after"]
                   or n["changed_rows"])
    outcome, code = outcome_of(differs, not_compared)
    assert (row["outcome"], n["exit"]) == (outcome, code)
    assert (row["complete"] == "true") == (not not_compared)
    assert row["order_changed"] in ("true", "false")


@pytest.mark.parametrize("name", JSON_CASES)
def test_an_expected_json_is_coherent(name):
    data = json.loads((CASES / name / "expected.json").read_bytes())
    assert data["case"] == name and data["expected_version"] == 1
    r, rows = data["result"], data["result"]["rows"]
    assert rows["before"] == rows["paired"] + rows["only_before"] + rows["duplicate_rows"]["before"] + rows["withheld_by_other_side"]["before"] + rows["null_key_rows"]["before"]
    assert rows["after"] == rows["paired"] + rows["only_after"] + rows["duplicate_rows"]["after"] + rows["withheld_by_other_side"]["after"] + rows["null_key_rows"]["after"]
    assert rows["paired"] == rows["unchanged"] + rows["changed"]
    cols = r["columns"]
    assert sorted(r["key"]) == r["key"] and r["key"] == cols["key"] and r["excluded"] == cols["excluded"]
    assert sorted(r["changed"]) == sorted(cols["compared"]) and cols["compared"] == sorted(cols["compared"])
    assert set(r["examples"]["changed"]) == set(cols["compared"])
    assert all(len(keys) <= 20 for keys in r["examples"]["changed"].values())
    items = r["not_compared"]
    differs = bool(r["schema"]["added"] or r["schema"]["removed"] or r["schema"]["retyped"] or rows["only_before"] or rows["only_after"]
                   or any(r["changed"].values()))
    assert (r["outcome"], r["exit"]) == outcome_of(differs, items)
    assert r["complete"] == (not items)
    assert rows["changed"] <= sum(r["changed"].values())
    # the examples agree with the counts they illustrate
    assert len(r["examples"]["only_before"]) == min(rows["only_before"], 20) and len(r["examples"]["only_after"]) == min(rows["only_after"], 20)
    for column, count in r["changed"].items():
        assert len(r["examples"]["changed"][column]) == min(count, 20), column


def test_the_streaming_expectations_say_what_the_scenario_says():
    """AE4, derived from the retro-correction scenario's description, not from running anything: RC1 and RC3 change
    property_region and nothing else; two keys of the mart move region; the dimension's revision 1 is closed and revision 2
    appears."""
    fct = json.loads((CASES / "streaming-retro-correction-fct-booking" / "expected.json").read_bytes())["result"]
    assert {c: n for c, n in fct["changed"].items() if n} == {"property_region": 2}
    assert fct["examples"]["changed"]["property_region"] == [["RC1"], ["RC3"]] and (fct["rows"]["before"], fct["rows"]["after"]) == (3, 3)
    assert (fct["outcome"], fct["exit"], fct["complete"]) == ("different", 1, True)
    mart = json.loads((CASES / "streaming-retro-correction-mart-booking-daily" / "expected.json").read_bytes())["result"]
    assert (mart["rows"]["only_before"], mart["rows"]["only_after"], mart["rows"]["paired"]) == (2, 2, 1)
    dim = json.loads((CASES / "streaming-retro-correction-dim-property-history" / "expected.json").read_bytes())["result"]
    assert dim["examples"]["only_after"] == [["P1", "2"]] and {c for c, n in dim["changed"].items() if n} == {"is_current", "valid_to"}


def test_no_expectation_holds_a_host_path_or_a_run_specific_value():
    for name in JSON_CASES:
        text = (CASES / name / "expected.json").read_text("utf-8")
        assert "/media/" not in text and "/workspace" not in text
    assert "/media/" not in MATRIX.read_text("utf-8")
