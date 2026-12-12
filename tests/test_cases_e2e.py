"""U9, R16-R18, AE1-AE9: every fixture case through the real command (a subprocess with a hard timeout), compared with its
hand-written expectation and with the independent replay. The report is turned back into the engine's record field by field, so a
field the report lost or invented fails here."""

import csv
import json
import sys

import pytest

from cli_helpers import TIMEOUT, as_json, quoted, relation, table_diff
from conftest import connect
from engine_helpers import REPO

sys.path.insert(0, str(REPO / "oracle"))
sys.path.insert(0, str(REPO / "scripts"))
import load_fixtures  # noqa: E402
import replay  # noqa: E402

CASES = REPO / "fixtures" / "cases"
NAMES = sorted(p.parent.name for p in CASES.glob("*/case.json"))
TSV = {r["case"]: r for r in csv.DictReader((REPO / "tests/expected/matrix.tsv").read_bytes().decode("utf-8").split("\n"), delimiter="\t") if r["case"]}
RECORD_FIELDS = ("outcome", "complete", "timed_out", "key", "excluded", "schema", "columns", "rows", "changed", "not_compared", "examples")


@pytest.fixture(scope="module")
def loaded():
    with connect("fixture_loader") as loader:
        for name in NAMES:
            load_fixtures.load(loader, load_fixtures.read_case(name))
    return True


def command(case):
    arguments = [relation(load_fixtures.side_names(case, "before")), relation(load_fixtures.side_names(case, "after")),
                 "--key", ",".join(quoted(k) for k in case["key"])]
    for column in case.get("exclude") or ():
        arguments += ["--exclude", quoted(column)]
    return arguments + ["--format", "json"]


def record_of(report):
    return {**{field: report[field] for field in RECORD_FIELDS}, "exit": report["exit_code"]}


@pytest.mark.parametrize("name", NAMES)
def test_the_command_gives_the_hand_written_expectation_and_the_replay_for_the_case(loaded, name):
    case = load_fixtures.read_case(name)
    process = table_diff(*command(case))
    report = as_json(process)
    assert process.returncode == report["exit_code"] == {"identical": 0, "different": 1, "incomplete": 2}[report["outcome"]], process.stderr
    assert process.stderr == b""
    record = record_of(report)
    replayed = replay.replay(case)
    assert replay.tsv_line(record) == replay.tsv_line(replayed)
    if name in TSV:
        want = TSV[name]
        assert {k: replay.tsv_line(record)[k] for k in replay.tsv_line(record)} == {k: want[k] for k in replay.tsv_line(record)}
    else:
        assert record == json.loads((CASES / name / "expected.json").read_bytes())["result"]
    assert report["values_shown"] is False and "changed_values" not in (report["examples"] or {})


def test_every_case_was_run_and_the_expectations_cover_exactly_these_cases():
    assert len(NAMES) == 332 == len(TSV) + len(list(CASES.glob("*/expected.json")))
    assert TIMEOUT >= 30
