"""Round 6 (decision 0009): the shape of a composite type is live, a server-side cancellation of the examples keeps the counts,
and the settings that enter the audited input functions are pinned."""

import time

import psycopg
import pytest

from conftest import connect
from table_diff import catalog, compare
from test_closure import changed, ddl

SCHEMA = "shapes"


@pytest.fixture
def loader():
    with connect("fixture_loader") as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        connection.execute(f"CREATE SCHEMA {SCHEMA}")
        yield connection
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def build(loader, *statements):
    for statement in statements:
        loader.execute(statement)


def run(before, after, hooks=None, connection_options=None, **options):
    with connect("diff_reader", **(connection_options or {})) as reader:
        return compare.compare(reader, (SCHEMA, before), (SCHEMA, after), ["id"], _hooks=hooks, **options)


def final_state(sql):
    with connect("fixture_loader") as connection:
        return connection.execute(sql).fetchone()


# --- P1-2: a composite's shape -------------------------------------------------------------------------------------------------------

def composite_setup(loader):
    build(loader, "CREATE TYPE shapes.comp AS (x text, y text)", "CREATE TABLE shapes.cb (id int, c shapes.comp)", "INSERT INTO shapes.cb VALUES (1, ROW('x', 'y'))",
          "CREATE VIEW shapes.cv AS SELECT id, c::text AS v FROM shapes.cb", "CREATE TABLE shapes.cref (id int, v text)", "INSERT INTO shapes.cref VALUES (1, '(x,y,)')")


def test_an_attribute_added_to_a_composite_in_the_window_is_detected_and_the_final_state_differs(loader):
    composite_setup(loader)
    hook = lambda: ddl("UPDATE shapes.cb SET c = ROW('q', 'y') WHERE id = 1", "ALTER TYPE shapes.comp ADD ATTRIBUTE z text")  # noqa: E731
    record = run("cv", "cref", {"after_lock": hook})
    assert final_state("SELECT (SELECT v FROM shapes.cv WHERE id = 1), (SELECT v FROM shapes.cref WHERE id = 1)") == ("(q,y,)", "(x,y,)")
    changed(record)


def test_an_attribute_added_and_dropped_again_in_the_window_is_detected_the_dropped_row_remains(loader):
    composite_setup(loader)
    hook = lambda: ddl("UPDATE shapes.cb SET c = ROW('q', 'y') WHERE id = 1", "ALTER TYPE shapes.comp ADD ATTRIBUTE z text", "ALTER TYPE shapes.comp DROP ATTRIBUTE z")  # noqa: E731
    changed(run("cv", "cref", {"after_lock": hook}))


def test_the_rowtype_of_a_table_used_as_a_column_type_is_covered_too_though_the_table_is_not_in_the_closure(loader):
    build(loader, "CREATE TABLE shapes.inner_t (x text, y text)", "CREATE TABLE shapes.ob (id int, c shapes.inner_t)", "INSERT INTO shapes.ob VALUES (1, ROW('x', 'y'))",
          "CREATE VIEW shapes.ov AS SELECT id, c::text AS v FROM shapes.ob", "CREATE TABLE shapes.oref (id int, v text)", "INSERT INTO shapes.oref VALUES (1, '(x,y,)')")
    hook = lambda: ddl("UPDATE shapes.ob SET c = ROW('q', 'y') WHERE id = 1", "ALTER TABLE shapes.inner_t ADD COLUMN z text")  # noqa: E731
    record = run("ov", "oref", {"after_lock": hook})
    assert final_state("SELECT (SELECT v FROM shapes.ov WHERE id = 1), (SELECT v FROM shapes.oref WHERE id = 1)") == ("(q,y,)", "(x,y,)")
    changed(record)


def test_an_attribute_renamed_and_renamed_back_in_the_window_is_detected_a_change_that_leaves_the_same_text_is_still_a_change(loader):
    composite_setup(loader)
    hook = lambda: ddl("UPDATE shapes.cb SET c = ROW('q', 'y') WHERE id = 1", "ALTER TYPE shapes.comp RENAME ATTRIBUTE y TO yy",  # noqa: E731
                       "ALTER TYPE shapes.comp RENAME ATTRIBUTE yy TO y")
    changed(run("cv", "cref", {"after_lock": hook}))


def test_a_nested_composite_is_covered(loader):
    build(loader, "CREATE TYPE shapes.inn AS (a int)", "CREATE TYPE shapes.out_t AS (n int, i shapes.inn)", "CREATE TABLE shapes.nb (id int, c shapes.out_t)",
          "INSERT INTO shapes.nb VALUES (1, ROW(1, ROW(2)))", "CREATE VIEW shapes.nv AS SELECT id, c::text AS v FROM shapes.nb",
          "CREATE TABLE shapes.nref (id int, v text)", "INSERT INTO shapes.nref VALUES (1, '(1,\"(2,)\")')")
    hook = lambda: ddl("UPDATE shapes.nb SET c = ROW(9, ROW(2)) WHERE id = 1", "ALTER TYPE shapes.inn ADD ATTRIBUTE b int")  # noqa: E731
    changed(run("nv", "nref", {"after_lock": hook}))


def test_a_composite_that_nobody_alters_is_complete_and_its_fingerprint_is_the_same_from_both_sessions(loader):
    composite_setup(loader)
    loader.execute("UPDATE shapes.cref SET v = '(x,y)'")
    record = run("cv", "cref")
    assert [item for item in record["not_compared"] if item["code"] == "opaque_dependency"] == [] and record["complete"] is True
    assert record["outcome"] == "identical" and record["rows"]["unchanged"] == 1


def test_the_closure_lists_every_reached_composite_with_a_fingerprint_that_changes_with_each_kind_of_change(loader):
    build(loader, "CREATE TYPE shapes.solo AS (a int, y text)", "CREATE VIEW shapes.sv AS SELECT 1 AS id, ROW(1, 'a')::shapes.solo::text AS v")

    def composites():
        with connect("diff_reader") as reader:
            return catalog.read_closure(reader, reader.execute("SELECT 'shapes.sv'::regclass::int8").fetchone()[0]).composites
    first = composites()
    assert [row[0] for row in first] == [final_state("SELECT 'shapes.solo'::regtype::oid::int8")[0]]
    seen = {first}
    for statement in ("ALTER TYPE shapes.solo ADD ATTRIBUTE z text", "ALTER TYPE shapes.solo RENAME ATTRIBUTE z TO w",
                      "ALTER TYPE shapes.solo ALTER ATTRIBUTE w TYPE varchar", "ALTER TYPE shapes.solo DROP ATTRIBUTE w"):
        ddl(statement)
        now = composites()
        assert now not in seen, statement
        seen.add(now)


# --- P2: a cancellation by the server, in the examples ------------------------------------------------------------------------------------

def test_examples_cancelled_by_the_server_keep_the_counts_that_prove_a_difference(loader, monkeypatch):
    build(loader, "CREATE TABLE shapes.a (id int, v text)", "INSERT INTO shapes.a VALUES (1, 'x'), (3, 'k')",
          "CREATE TABLE shapes.b (id int, v text)", "INSERT INTO shapes.b VALUES (2, 'x'), (3, 'k')")
    original = compare.read_examples
    seen = {}

    def slow_examples(session, *args, **kwargs):
        session.deadline = time.monotonic() + 0.3         # the time that remains when the examples start
        try:
            session.run("SELECT pg_catalog.pg_sleep(3)")   # the server cancels it: the transaction is now aborted
        except compare.Timeout:
            seen["cancelled"] = True
            raise
        return original(session, *args, **kwargs)
    monkeypatch.setattr(compare, "read_examples", slow_examples)
    record = run("a", "b")
    assert seen == {"cancelled": True}
    assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("different", 1, False, True), record["not_compared"]
    assert record["rows"] == {"before": 2, "after": 2, "paired": 1, "only_before": 1, "only_after": 1, "unchanged": 1, "changed": 0,
                              "duplicate_keys": {"before": 0, "after": 0}, "duplicate_rows": {"before": 0, "after": 0},
                              "withheld_by_other_side": {"before": 0, "after": 0}, "null_key_rows": {"before": 0, "after": 0}}, record["rows"]
    assert record["changed"] == {"v": 0}, record["changed"]
    assert record["examples"] is None


# --- P3-1: settings that enter the audited input functions are pinned ---------------------------------------------------------------------------

def test_the_role_cannot_change_what_a_timezone_abbreviation_means(loader):
    build(loader, "CREATE TABLE shapes.tz (id int, s text)", "INSERT INTO shapes.tz VALUES (1, '2026-01-01')",
          "CREATE VIEW shapes.tv AS SELECT id, (s || ' 12:00 IST')::timestamptz AS t FROM shapes.tz",
          "CREATE TABLE shapes.tref (id int, t timestamptz)", "INSERT INTO shapes.tref VALUES (1, '2026-01-01 10:00+00')")
    base = run("tv", "tref")
    assert [item for item in base["not_compared"] if item["code"] == "opaque_dependency"] == []
    assert run("tv", "tref", connection_options={"options": "-c timezone_abbreviations=India"}) == base
    assert run("tv", "tref", connection_options={"options": "-c timezone_abbreviations=Australia"}) == base


def test_the_role_cannot_change_how_an_array_literal_reads_null(loader):
    build(loader, "CREATE TABLE shapes.an (id int, s text)", "INSERT INTO shapes.an VALUES (1, '{a,NULL}')",
          "CREATE VIEW shapes.av AS SELECT id, coalesce((s::text[])[2], 'was null') AS v FROM shapes.an",
          "CREATE TABLE shapes.aref (id int, v text)", "INSERT INTO shapes.aref VALUES (1, 'was null')")
    base = run("av", "aref")
    assert [item for item in base["not_compared"] if item["code"] == "opaque_dependency"] == [] and base["outcome"] == "identical"
    assert run("av", "aref", connection_options={"options": "-c array_nulls=off"}) == base


def test_the_role_cannot_change_how_quote_ident_writes_a_name(loader):
    build(loader, "CREATE TABLE shapes.qi (id int, s text)", "INSERT INTO shapes.qi VALUES (1, 'abc'), (2, 'Abc')",
          "CREATE VIEW shapes.qv AS SELECT id, quote_ident(s) AS v FROM shapes.qi",
          "CREATE TABLE shapes.qref (id int, v text)", "INSERT INTO shapes.qref VALUES (1, 'abc'), (2, '\"Abc\"')")
    base = run("qv", "qref")
    assert [item for item in base["not_compared"] if item["code"] == "opaque_dependency"] == [] and base["outcome"] == "identical"
    assert run("qv", "qref", connection_options={"options": "-c quote_all_identifiers=on"}) == base


def test_an_order_dependent_aggregate_in_a_view_can_change_with_the_plan_the_stated_limit_of_section_7_row_22(loader):
    """A stated limit, shown so the statement stays true (reviewer P3-2): the value of `sum(float8)` depends on the order its rows
    are read, and the order is the planner's. The same view gives a different record when the role's planner settings choose an index
    scan. The engine pins no planner setting; a view of this kind is compared as what it returned on this run. If a later round
    refuses these aggregates this test fails, and the row and the test are then changed together."""
    build(loader, "CREATE TABLE shapes.fa (g int, k int, x float8)", "CREATE INDEX ON shapes.fa (g, k)",
          "INSERT INTO shapes.fa VALUES (1, 2, 1e20), (1, 3, 1), (1, 1, -1e20)",
          "CREATE VIEW shapes.fv AS SELECT g AS id, sum(x) AS v FROM shapes.fa GROUP BY g",
          "CREATE TABLE shapes.fref (id int, v float8)", "INSERT INTO shapes.fref VALUES (1, 0)")
    default = run("fv", "fref")
    index_scan = run("fv", "fref", connection_options={"options": "-c enable_seqscan=off -c enable_bitmapscan=off"})
    assert (default["outcome"], default["complete"]) == ("identical", True), default
    assert (index_scan["outcome"], index_scan["complete"]) == ("different", True), index_scan


def test_the_settings_the_engine_pins_are_exactly_these():
    assert compare.SETTINGS == {"TimeZone": "UTC", "DateStyle": "ISO, MDY", "extra_float_digits": "1", "bytea_output": "hex", "IntervalStyle": "postgres",
                                "row_security": "off", "search_path": "pg_catalog, pg_temp", "jit": "off", "timezone_abbreviations": "Default",
                                "array_nulls": "on", "quote_all_identifiers": "off", "gin_fuzzy_search_limit": "0"}
