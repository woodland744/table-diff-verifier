"""U9, R14, KTD11: the same inputs give the same report bytes, whatever the process hash seed, TZ, the session's TimeZone, DateStyle,
IntervalStyle, extra_float_digits and bytea_output before the tool's own settings, the order of rows, and the order of columns."""

import json
import sys

import pytest

from cli_helpers import as_json, quoted, relation, table_diff
from conftest import connect
from engine_helpers import REPO

sys.path.insert(0, str(REPO / "scripts"))
import load_fixtures  # noqa: E402

sys.path.insert(0, str(REPO / "tests"))
from test_cases_engine import variant  # noqa: E402

CASES = REPO / "fixtures" / "cases"
SAMPLE = ["hand-all-supported-types-identical", "hand-float-nan-and-negative-zero", "hand-timestamptz-one-instant-in-two-zones",
          "hand-duplicate-key-and-another-change", "hand-adversarial-unicode", "hand-composite-key", "hand-text-case-insensitive-collation",
          "streaming-retro-correction-fct-booking", "matrix-numeric10_2-value-changed", "matrix-bytea-value-changed", "matrix-timestamptz-value-changed",
          "matrix-float8-value-changed"]
ENVIRONMENTS = [
    {"PYTHONHASHSEED": "0"}, {"PYTHONHASHSEED": "1"}, {"PYTHONHASHSEED": "4242"}, {"TZ": "Asia/Kolkata"}, {"TZ": "America/Los_Angeles", "LC_ALL": "C"},
    {"PGOPTIONS": "-c TimeZone=Pacific/Auckland -c DateStyle=German,DMY -c IntervalStyle=sql_standard -c extra_float_digits=-8 -c bytea_output=escape"},
    {"PGTZ": "Asia/Tokyo", "PGOPTIONS": "-c DateStyle=SQL,DMY -c standard_conforming_strings=off"},
]


def command(case, *options):
    arguments = [relation(load_fixtures.side_names(case, "before")), relation(load_fixtures.side_names(case, "after")),
                 "--key", ",".join(quoted(k) for k in case["key"])]
    for column in case.get("exclude") or ():
        arguments += ["--exclude", quoted(column)]
    return arguments + ["--format", "json", *options]


@pytest.fixture(scope="module")
def loaded():
    with connect("fixture_loader") as loader:
        for name in SAMPLE:
            load_fixtures.load(loader, load_fixtures.read_case(name))


def run(case, env=None, *options):
    process = table_diff(*command(case, *options), env=env)
    assert process.returncode in (0, 1, 2) and process.stderr == b"", process.stderr
    return process.stdout


@pytest.mark.parametrize("name", SAMPLE)
def test_the_report_bytes_do_not_depend_on_the_hash_seed_the_time_zone_or_the_session_settings(loaded, name):
    case = load_fixtures.read_case(name)
    base = run(case, None, "--show-values")
    assert base == run(case, None, "--show-values")
    for env in ENVIRONMENTS:
        assert run(case, env, "--show-values") == base, env


def normal(text, case_name):
    """The report with the schema names of a variant folded away: only they may differ (the variant lives in a schema of its own)."""
    data = json.loads(text)
    for side in ("before", "after"):
        data[side]["schema"] = "S"
    return data


@pytest.mark.parametrize("mode", ["rows-reversed", "rows-shuffled", "columns-shuffled"])
@pytest.mark.parametrize("name", SAMPLE)
def test_permuted_rows_and_columns_give_the_same_report_except_the_column_order_entry(loaded, name, mode):
    base_case = load_fixtures.read_case(name)
    case = variant(base_case, mode)
    with connect("fixture_loader") as loader:
        load_fixtures.load(loader, case)
    base, got = normal(run(base_case, None, "--show-values"), name), normal(run(case, None, "--show-values"), name)
    if mode == "columns-shuffled":
        base["schema"]["order_changed"] = got["schema"]["order_changed"] = None
    assert got == base
