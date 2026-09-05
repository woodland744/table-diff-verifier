"""Every case through the engine against the hand-written expectations, two-sided and exact (U7, R16, R17), with the
structural guard on every one, and the result shown not to depend on row order, column order or the order the key is declared in
(KTD11)."""

import copy
import csv
import json
import random
import sys
from pathlib import Path

import pytest

from conftest import connect
from engine_helpers import REPO, assert_partitions, load, sides_of
from table_diff import compare

sys.path.insert(0, str(REPO / "oracle"))
import replay  # noqa: E402  (only its TSV formatting of a record is used here: the replay's rules are not)

CASES = REPO / "fixtures" / "cases"
NAMES = sorted(p.parent.name for p in CASES.glob("*/case.json"))
TSV = {r["case"]: r for r in csv.DictReader((REPO / "tests/expected/matrix.tsv").read_text("utf-8").splitlines(), delimiter="\t")}


@pytest.fixture(scope="module")
def reader():
    with connect("diff_reader") as connection:
        yield connection


@pytest.fixture(scope="module")
def loaded():
    from conftest import connect as c
    import load_fixtures

    with c("fixture_loader") as loader:
        for name in NAMES:
            load_fixtures.load(loader, load_fixtures.read_case(name))
    return True


def engine(reader, name, **options):
    case, before, after = sides_of(name)
    return compare.compare(reader, before, after, case["key"], case.get("exclude") or (), **options), before, after


@pytest.mark.parametrize("name", NAMES)
def test_the_engine_equals_the_hand_written_expectation_and_loses_nothing(reader, loaded, name):
    record, before, after = engine(reader, name)
    assert_partitions(record, reader, before, after)
    if name in TSV:
        got, want = replay.tsv_line(record), TSV[name]
        assert {k: got[k] for k in got} == {k: want[k] for k in got}
    else:
        assert record == json.loads((CASES / name / "expected.json").read_bytes())["result"]


def test_every_expectation_was_exercised():
    assert len(TSV) + len([n for n in NAMES if n not in TSV]) == len(NAMES) == 332


# --- order independence --------------------------------------------------------------------------------------------------------

def variant(case, mode):
    """A copy of `case` under its own schema with its rows, columns or key declaration permuted."""
    case = copy.deepcopy(case)
    case["case"] = f"{case['case'][:40]}-{mode}"
    for side in ("before", "after"):
        case[side]["schema"] = case["case"]
    rng = random.Random(7)
    if mode == "rows-reversed":
        for side in ("before", "after"):
            case[side]["rows"].reverse()
    elif mode == "rows-shuffled":
        for side in ("before", "after"):
            rng.shuffle(case[side]["rows"])
    elif mode == "columns-shuffled":
        names = sorted({c["name"] for s in ("before", "after") for c in case[s]["columns"]})
        rank = dict(zip(names, random.Random(3).sample(range(len(names)), len(names))))   # one order of names for both sides
        for side in ("before", "after"):
            order = sorted(range(len(case[side]["columns"])), key=lambda i: rank[case[side]["columns"][i]["name"]])
            case[side]["columns"] = [case[side]["columns"][i] for i in order]
            case[side]["rows"] = [[row[i] for i in order] for row in case[side]["rows"]]
    elif mode == "key-reversed":
        case["key"] = list(reversed(case["key"]))
    return case


def order_changed(case):
    before = [c["name"] for c in case["before"]["columns"]]
    after = [c["name"] for c in case["after"]["columns"]]
    common_before = [n for n in before if n in after]
    return common_before != [n for n in after if n in before]


@pytest.mark.parametrize("mode", ["rows-reversed", "rows-shuffled", "columns-shuffled"])
@pytest.mark.parametrize("name", NAMES)
def test_row_and_column_order_do_not_change_the_result(reader, loaded, name, mode):
    import load_fixtures

    base, _, _ = engine(reader, name)
    case = variant(load_fixtures.read_case(name), mode)
    before, after = load(case)
    got = compare.compare(reader, before, after, case["key"], case.get("exclude") or ())
    expected_order = order_changed(case)
    assert got["schema"]["order_changed"] is expected_order
    base["schema"]["order_changed"] = got["schema"]["order_changed"] = None
    assert got == base
    if mode != "columns-shuffled":
        assert expected_order == order_changed(load_fixtures.read_case(name))


@pytest.mark.parametrize("name", [n for n in NAMES if len(json.loads((CASES / n / "case.json").read_bytes())["key"]) > 1])
def test_the_order_the_key_is_declared_in_does_not_change_the_result(reader, loaded, name):
    import load_fixtures

    base, _, _ = engine(reader, name)
    case = variant(load_fixtures.read_case(name), "key-reversed")
    before, after = load(case)
    assert compare.compare(reader, before, after, case["key"], case.get("exclude") or ()) == base
