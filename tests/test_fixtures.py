"""Fixture format, loader, matrix and vendored phases (U3, R16, R18, R21, KTD10).

Every case is data. These tests prove that each loads into PostgreSQL as `fixture_loader` and reads back typed, that the
matrix and the converted streaming cases regenerate byte for byte, that the vendored file is what SOURCES.json says, and
that a case whose declared type and value disagree is refused naming the case and the rule, never the value."""

import copy
import datetime
import decimal
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import convert_streaming  # noqa: E402
import fixture_types  # noqa: E402
import gen_matrix  # noqa: E402
import load_fixtures  # noqa: E402
from conftest import connect  # noqa: E402

NAMES = load_fixtures.case_names()


def test_the_case_set_is_the_matrix_the_hand_written_cases_and_the_streaming_phases():
    kinds = {}
    for name in NAMES:
        kinds.setdefault(load_fixtures.read_case(name)["kind"], []).append(name)
    assert {k: len(v) for k, v in kinds.items()} == {"matrix": 312, "hand": 17, "streaming": 3}
    assert all(n.startswith({"matrix": "matrix-", "hand": "hand-", "streaming": "streaming-"}[k]) for k, v in kinds.items() for n in v)
    assert len(set(NAMES)) == len(NAMES) == 332


@pytest.mark.parametrize("name", NAMES)
def test_a_case_is_structurally_valid_and_its_file_is_canonical_ascii_json(name):
    raw = (REPO / "fixtures" / "cases" / name / "case.json").read_bytes()
    raw.decode("ascii") if not name.startswith("hand-") else raw.decode("utf-8")
    case = load_fixtures.read_case(name)
    load_fixtures.validate(case)
    assert re.fullmatch(r"[a-z0-9_-]{1,63}", name)
    if case["kind"] != "hand":
        assert raw == (json.dumps(case, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def test_the_matrix_crosses_every_supported_type_with_every_kind_that_applies():
    declared = set(gen_matrix.SAMPLES)
    assert {fixture_types.split(t)[0] for t in declared} == set(fixture_types.SUPPORTED)
    names = set(NAMES)
    value_kinds = ["identical", "value-changed", "null-to-value", "value-to-null", "null-on-both-sides", "column-added",
                   "column-removed", "column-excluded", "column-order-changed"]
    key_kinds = ["key-only-before", "key-only-after", "key-duplicate-before", "key-duplicate-after", "key-duplicate-both",
                 "key-duplicate-before-and-another-key-changed", "key-null-key-before", "key-null-key-after"]
    for t in declared:
        for kind in value_kinds + key_kinds:
            assert f"matrix-{gen_matrix.slug(t)}-{kind}" in names, (t, kind)
    assert sum(1 for n in names if n.startswith("matrix-retype-")) == 2 * len(gen_matrix.COMPARABLE) + len(gen_matrix.INCOMPARABLE)
    assert {n for n in names if n.startswith("matrix-unsupported-")} == {
        f"matrix-unsupported-{gen_matrix.slug(t)}" for t in gen_matrix.UNSUPPORTED_SAMPLES}
    assert set(gen_matrix.UNSUPPORTED_SAMPLES) == fixture_types.UNSUPPORTED


def test_no_two_matrix_cases_hold_the_same_data():
    seen = {}
    for relative, data in gen_matrix.generate().items():
        case = json.loads(data)
        content = json.dumps({k: case[k] for k in ("before", "after", "key", "exclude")}, sort_keys=True)
        assert content not in seen, (relative, seen[content])
        seen[content] = relative
    assert len(seen) == 312


def test_the_matrix_regenerates_byte_identical_and_a_changed_type_list_is_drift(monkeypatch):
    committed = gen_matrix.committed()
    assert gen_matrix.generate() == committed
    monkeypatch.setitem(gen_matrix.SAMPLES, "timestamptz", gen_matrix.SAMPLES["timestamptz"][::-1])
    assert gen_matrix.generate() != committed
    monkeypatch.delitem(gen_matrix.SAMPLES, "timestamptz")
    assert set(gen_matrix.generate()) != set(committed)


def test_the_streaming_cases_regenerate_byte_identical_from_the_vendored_phases(monkeypatch):
    have = {str(p.relative_to(convert_streaming.CASES)): p.read_bytes() for p in sorted(convert_streaming.CASES.glob("streaming-*/case.json"))}
    assert convert_streaming.generate() == have and len(have) == 3
    monkeypatch.setitem(convert_streaming.TABLES["fct_booking"], "columns", convert_streaming.TABLES["fct_booking"]["columns"][:-1])
    assert convert_streaming.generate() != have


def test_the_vendored_file_is_the_one_sources_json_records_and_no_host_path_is_recorded():
    sources = json.loads((REPO / "fixtures" / "SOURCES.json").read_bytes())
    assert [s["target"] for s in sources] == ["fixtures/streaming/retro-correction.json"]
    for entry in sources:
        assert hashlib.sha256((REPO / entry["target"]).read_bytes()).hexdigest() == entry["sha256"]
        assert re.fullmatch(r"[0-9a-f]{40}", entry["ref_commit"]) and re.fullmatch(r"[0-9a-f]{40}", entry["last_changed_commit"])
        assert entry["origin"] == "streaming-reference-platform" and not entry["path"].startswith("/")
    assert "/media/" not in (REPO / "fixtures" / "SOURCES.json").read_text("utf-8")


def test_the_retro_correction_phases_hold_what_the_hand_derivation_needs():
    """AE4's premise, read from the vendored file by hand: phase 1 and 2 hold bookings RC1..RC3; RC1 and RC3 move region."""
    phases = {p["phase"]: p["fct_booking"] for p in json.loads((REPO / "fixtures/streaming/retro-correction.json").read_bytes())["phases"]}
    before, after = ({r["booking_id"]: r for r in rows} for rows in (phases[1], phases[2]))
    assert sorted(before) == sorted(after) == ["RC1", "RC2", "RC3"]
    changed = {(k, c) for k in before for c in before[k] if before[k][c] != after[k][c]}
    assert changed == {("RC1", "property_region"), ("RC3", "property_region")}


# --- the typed read-back -------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def loader_connection():
    with connect("fixture_loader") as connection:
        yield connection


@pytest.mark.parametrize("name", NAMES)
def test_every_case_loads_and_reads_back_typed(loader_connection, name):
    load_fixtures.load(loader_connection, load_fixtures.read_case(name))


def column(connection, case, field, name):
    schema, relation = load_fixtures.side_names(case, field)
    from psycopg import sql

    query = sql.SQL("SELECT {} FROM {}.{} ORDER BY 1").format(sql.Identifier(name), sql.Identifier(schema), sql.Identifier(relation))
    return [row[0] for row in connection.execute(query).fetchall()]


def loaded(connection, name):
    case = load_fixtures.read_case(name)
    load_fixtures.load(connection, case)
    return case


def test_exact_decimals_keep_their_scale(loader_connection):
    case = loaded(loader_connection, "hand-numeric-scale-and-row-order")
    assert [str(v) for v in column(loader_connection, case, "before", "n")] == ["1.0", "2.5", "3"]
    assert [str(v) for v in column(loader_connection, case, "after", "n")] == ["1.00", "2.50", "3.000"]


def test_nan_and_negative_zero_survive(loader_connection):
    case = loaded(loader_connection, "hand-float-nan-and-negative-zero")
    values = column(loader_connection, case, "before", "f")      # PostgreSQL orders -inf, -0 and 0 together, then +inf, NaN last
    assert sum(1 for v in values if math.isnan(v)) == 1 and values[0] == -math.inf and values[-2] == math.inf
    assert [math.copysign(1, v) for v in values if v == 0] == [-1.0]
    assert [math.copysign(1, v) for v in column(loader_connection, case, "after", "f") if v == 0] == [1.0]


def test_char_is_padded_and_text_keeps_its_trailing_space(loader_connection):
    case = loaded(loader_connection, "hand-char-padding-and-trailing-spaces")
    assert column(loader_connection, case, "before", "c") == ["a  ", "b  "]
    assert column(loader_connection, case, "before", "t") == ["a", "b "]


def test_timestamps_are_instants_and_bytea_and_big_integers_are_exact(loader_connection):
    case = loaded(loader_connection, "hand-timestamptz-one-instant-in-two-zones")
    first, second = column(loader_connection, case, "before", "t")[0], column(loader_connection, case, "after", "t")[0]
    assert first == second == datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
    case = loaded(loader_connection, "matrix-int8-identical")
    assert column(loader_connection, case, "before", "v") == [9007199254740993] * 3
    case = loaded(loader_connection, "matrix-bytea-value-changed")
    assert column(loader_connection, case, "before", "v")[0] == bytes.fromhex("00ff")


def test_a_nondeterministic_collation_is_in_effect_where_a_case_declares_one(loader_connection):
    case = loaded(loader_connection, "hand-text-case-insensitive-collation")
    schema = load_fixtures.side_names(case, "before")[0]
    found = loader_connection.execute(
        'SELECT collisdeterministic FROM pg_collation c JOIN pg_namespace n ON n.oid = c.collnamespace WHERE n.nspname = %s AND collname = %s',
        [schema, "ci"]).fetchone()
    assert found == (False,)


@pytest.mark.parametrize("name", ["hand-adversarial-quotes-and-dots", "hand-adversarial-mixed-case", "hand-adversarial-unicode",
                                  "hand-adversarial-reserved-words"])
def test_adversarial_names_are_created_exactly_through_identifier_composition(loader_connection, name):
    case = loaded(loader_connection, name)
    for field in ("before", "after"):
        schema, relation = load_fixtures.side_names(case, field)
        found = loader_connection.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname = %s",
            [schema, relation]).fetchone()
        assert found == (1,), (name, field)
        for col in case[field]["columns"]:
            assert loader_connection.execute(
                "SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = %s AND c.relname = %s AND a.attname = %s AND a.attnum > 0", [schema, relation, col["name"]]).fetchone() == (1,)


def test_the_read_back_notices_a_value_that_was_changed_after_loading(loader_connection):
    case = loaded(loader_connection, "matrix-int4-value-changed")
    schema, relation = load_fixtures.side_names(case, "before")
    from psycopg import sql

    loader_connection.execute(sql.SQL("UPDATE {}.{} SET v = v + 1 WHERE id = 1").format(sql.Identifier(schema), sql.Identifier(relation)))
    with pytest.raises(load_fixtures.FixtureError) as caught:
        load_fixtures.read_back(loader_connection, case, "before", set())
    assert str(caught.value) == "matrix-int4-value-changed: before does not read back as written"


# --- typed equality of the read-back, and refused cases ------------------------------------------------------------------

def test_typed_equality_distinguishes_what_a_loose_comparison_would_merge():
    same = load_fixtures.same
    assert same("float", math.nan, math.nan) and not same("float", -0.0, 0.0) and same("float", -0.0, -0.0)
    assert same("numeric", decimal.Decimal("1.00"), decimal.Decimal("1.00")) and not same("numeric", decimal.Decimal("1.0"), decimal.Decimal("1.00"))
    aware = datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc)
    assert same("timestamptz", aware, aware.astimezone(datetime.timezone(datetime.timedelta(hours=5))))
    assert not same("timestamp", aware.replace(tzinfo=None), aware)
    assert not same("integer", 1, True) and same("text", "a", "a") and not same("text", "a", None) and same("text", None, None)


MARKER = "canary-7f3c"


def refused(case_changes):
    case = copy.deepcopy(load_fixtures.read_case("matrix-int4-identical"))
    case["case"] = "refused-case"
    case_changes(case)
    with pytest.raises(load_fixtures.FixtureError) as caught:
        load_fixtures.validate(case)
    assert str(caught.value).startswith("refused-case: ") and MARKER not in str(caught.value)
    return str(caught.value)


@pytest.mark.parametrize(("rule", "change"), [
    ("a value of type int4 is not written as its type requires", lambda c: c["before"]["rows"][0].__setitem__(1, MARKER)),
    ("a value of type int4 is not written as its type requires", lambda c: c["before"]["rows"][0].__setitem__(1, True)),
    ("a timestamp value must not carry a UTC offset", lambda c: (c["before"]["columns"][1].update(type="timestamp"),
                                                               c["before"]["rows"][0].__setitem__(1, "2026-01-02T03:04:05+00:00"))),
    ("a timestamptz value must carry a UTC offset", lambda c: (c["before"]["columns"][1].update(type="timestamptz"),
                                                              c["before"]["rows"][0].__setitem__(1, "2026-01-02T03:04:05"))),
    ("a value of type bytea is not written as its type requires", lambda c: (c["before"]["columns"][1].update(type="bytea"),
                                                                    c["before"]["rows"][0].__setitem__(1, {"hex": MARKER}))),
    ("a value of type numeric is not written as its type requires", lambda c: (c["before"]["columns"][1].update(type="numeric"),
                                                                      c["before"]["rows"][0].__setitem__(1, MARKER))),
    ("unsupported column type", lambda c: c["before"]["columns"][1].update(type=f"{MARKER}; drop table x")),
    ("unsupported column type", lambda c: c["before"]["columns"][1].update(type="int4)")),
    ("before row does not match its columns", lambda c: c["before"]["rows"][0].append(1)),
    ("before columns are not distinct names", lambda c: c["before"]["columns"][1].update(name="id")),
    ("a key column is missing from a side", lambda c: c.update(key=[MARKER])),
])
def test_a_case_whose_declared_type_and_value_disagree_is_refused_with_its_name_and_the_rule(rule, change):
    assert refused(change) == f"refused-case: {rule}"
