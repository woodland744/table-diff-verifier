"""The comparison engine (U7, R3, R4, R7, R9, R12, R13): the acceptance examples, the honesty rules, the snapshot, the deadline,
and errors that never carry a value. Cases that live in fixtures are checked against their hand-written expectations in
test_cases_engine.py; the scenarios here need ad-hoc relations, a second session, a slow view or a changed role."""

import time

import psycopg
import pytest
from psycopg import sql

from conftest import connect
from engine_helpers import assert_partitions, load, make_case, run
from table_diff import compare, identifiers
from table_diff.errors import EngineError

INT, TEXT = "int4", "text"


def case_of(name, before_rows, after_rows, columns=((" id", INT), ("v", TEXT)), **extra):
    columns = [(n.strip(), t) for n, t in columns]
    return make_case(name, (columns, before_rows), (columns, after_rows), ["id"], **extra)


def check(record, case):
    before, after = load(case)
    with connect("diff_reader") as reader:
        assert_partitions(record, reader, before, after)
    return record


def go(case, **options):
    return check(run(case, **options), case)


# --- the acceptance examples ----------------------------------------------------------------------------------------------------

def test_ae1_same_rows_in_another_order_and_1_0_against_1_00_are_identical_and_complete():
    record = go(make_case("eng-ae1", ([("id", INT), ("n", "numeric")], [[1, "1.0"], [2, "2.50"]]),
                          ([("id", INT), ("n", "numeric")], [[2, "2.5"], [1, "1.00"]]), ["id"]))
    assert (record["outcome"], record["exit"], record["complete"]) == ("identical", 0, True)


def test_ae2_a_duplicate_is_listed_and_not_compared_and_another_keys_change_is_still_counted():
    record = go(case_of("eng-ae2", [[1, "a"], [1, "b"], [2, "x"]], [[1, "a"], [2, "y"]]))
    assert (record["outcome"], record["exit"], record["complete"]) == ("different", 1, False)
    assert record["rows"]["duplicate_keys"] == {"before": 1, "after": 0} and record["rows"]["withheld_by_other_side"] == {"before": 0, "after": 1}
    assert record["changed"] == {"v": 1} and record["examples"]["duplicate_before"] == [["1"]]
    assert record["rows"]["only_after"] == 0 and record["rows"]["only_before"] == 0


def test_ae2_a_duplicate_alone_is_incomplete_exit_2_with_no_only_after_key():
    record = go(case_of("eng-ae2b", [[1, "a"], [1, "b"], [2, "x"]], [[1, "a"], [2, "x"]]))
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False)
    assert record["rows"]["only_after"] == 0 and record["not_compared"] == [{"code": "duplicate_key", "side": "before"}]


def test_ae5_text_that_differs_only_in_case_is_changed_under_a_case_insensitive_collation():
    case = make_case("eng-ae5", ([("id", INT), ("v", TEXT)], [[1, "A"]]), ([("id", INT), ("v", TEXT)], [[1, "a"]]), ["id"],
                     collations={"ci": {"locale": "und-u-ks-level2"}})
    for side in ("before", "after"):
        case[side]["columns"][1]["collation"] = "ci"
    assert go(case)["changed"] == {"v": 1}


def test_ae7_a_jsonb_column_is_not_compared_and_identical_other_values_give_exit_2_never_0():
    record = go(make_case("eng-ae7", ([("id", INT), ("d", "jsonb"), ("n", INT)], [[1, '{"a": 1}', 5]]),
                          ([("id", INT), ("d", "jsonb"), ("n", INT)], [[1, '{"a": 2}', 5]]), ["id"]))
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False)
    assert record["not_compared"] == [{"code": "unsupported_type", "column": "d"}] and record["changed"] == {"n": 0}


def test_ae3_int4_to_int8_with_equal_values_is_a_schema_difference_only_and_timestamp_to_timestamptz_is_not_compared():
    record = go(make_case("eng-ae3a", ([("id", INT), ("v", "int4")], [[1, 5]]), ([("id", INT), ("v", "int8")], [[1, 5]]), ["id"]))
    assert (record["outcome"], record["exit"], record["complete"]) == ("different", 1, True)
    assert record["schema"]["retyped"] == [{"column": "v", "before": "integer", "after": "bigint"}] and record["changed"] == {"v": 0}
    record = go(make_case("eng-ae3b", ([("id", INT), ("v", "timestamp")], [[1, "2026-01-02T03:04:05"]]),
                          ([("id", INT), ("v", "timestamptz")], [[1, "2026-01-02T03:04:05+00:00"]]), ["id"]))
    assert (record["outcome"], record["exit"], record["complete"]) == ("different", 1, False)
    assert record["not_compared"] == [{"code": "incomparable_retype", "column": "v"}] and record["columns"]["compared"] == []


def test_ae9_a_difference_only_in_an_excluded_column_is_identical_and_the_column_is_listed():
    record = go(make_case("eng-ae9", ([("id", INT), ("a", INT), ("run", TEXT)], [[1, 1, "r1"]]),
                          ([("id", INT), ("a", INT), ("run", TEXT)], [[1, 1, "r2"]]), ["id"], ["run"]))
    assert (record["outcome"], record["complete"], record["excluded"]) == ("identical", True, ["run"])


def test_an_excluded_column_that_is_added_is_still_a_schema_difference_but_never_incomplete():
    record = go(make_case("eng-excl", ([("id", INT)], [[1]]), ([("id", INT), ("meta", "jsonb")], [[1, "{}"]]), ["id"], ["meta"]))
    assert (record["outcome"], record["complete"]) == ("different", True) and record["schema"]["added"] == ["meta"]


# --- the ordinary input stays complete: each conservative rule has an off-path test --------------------------------------------------

def test_off_path_no_duplicate_no_null_no_unsupported_no_incomparable_retype_and_no_timeout_stay_complete_exit_0():
    columns = [("id", INT), ("t", TEXT), ("n", "numeric"), ("ts", "timestamptz")]
    rows = [[1, "a", "1.5", "2026-01-02T03:04:05+00:00"], [2, "b", "2.5", "2026-01-03T03:04:05+00:00"]]
    record = go(make_case("eng-offpath", (columns, rows), (columns, list(reversed(rows))), ["id"]), timeout=60)
    assert (record["outcome"], record["exit"], record["complete"], record["timed_out"], record["not_compared"]) == ("identical", 0, True, False, [])


def test_off_path_a_comparable_retype_does_not_make_the_result_incomplete():
    record = go(make_case("eng-offretype", ([("id", INT), ("v", "numeric(10,2)")], [[1, "5.00"]]), ([("id", INT), ("v", "int8")], [[1, 5]]), ["id"]))
    assert record["complete"] is True and record["changed"] == {"v": 0}


def test_off_path_a_duplicate_on_one_side_does_not_withhold_other_keys_of_the_other_side():
    record = go(case_of("eng-offdup", [[1, "a"], [1, "b"], [2, "x"], [3, "y"]], [[1, "a"], [2, "x"], [3, "y"], [4, "z"]]))
    assert record["rows"]["paired"] == 2 and record["rows"]["only_after"] == 1 and record["rows"]["unchanged"] == 2


# --- traps of the rules document, through the engine -------------------------------------------------------------------------------

def test_text_that_differs_only_in_unicode_normalisation_form_or_as_the_empty_string_is_changed():
    composed, decomposed = "\u00e9", "e\u0301"
    case = case_of("eng-traps", [[1, composed], [2, ""], [3, "same"], [4, None]], [[1, decomposed], [2, None], [3, "same"], [4, ""]])
    record = go(case)
    assert record["changed"] == {"v": 3} and record["examples"]["changed"]["v"] == [["1"], ["2"], ["4"]]


def test_uuid_input_case_and_numeric_scale_and_float_zero_signs_are_not_differences():
    case = make_case("eng-equal", ([("id", INT), ("u", "uuid"), ("n", "numeric"), ("f", "float8")],
                                   [[1, "ABCDEF00-0000-0000-0000-000000000001", "1.0", {"float": "-0"}]]),
                     ([("id", INT), ("u", "uuid"), ("n", "numeric"), ("f", "float8")],
                      [[1, "abcdef00-0000-0000-0000-000000000001", "1.00", 0.0]]), ["id"])
    assert go(case)["outcome"] == "identical"


# --- null keys and NULL values -------------------------------------------------------------------------------------------------

def test_null_keys_on_both_sides_are_counted_listed_and_never_paired_with_each_other():
    record = go(make_case("eng-nullkeys", ([("id", INT), ("v", TEXT)], [[1, "a"], [None, "x"], [None, "y"]]),
                          ([("id", INT), ("v", TEXT)], [[1, "a"], [None, "x"]]), ["id"]))
    assert record["rows"]["null_key_rows"] == {"before": 2, "after": 1} and record["rows"]["paired"] == 1
    assert record["examples"]["null_key_before"] == [[None]] and (record["outcome"], record["exit"]) == ("incomplete", 2)


def test_null_key_examples_hold_one_more_than_the_cap_so_the_report_can_tell_a_cut_from_a_whole_list():
    """P2-1: three distinct null-key tuples with a cap of 2 give 3 listed (the report trims to 2 and says so); one tuple on two rows gives 1."""
    case = make_case("eng-nullkeys-cap", ([("a", INT), ("b", INT), ("v", TEXT)], [[None, 1, "x"], [None, 2, "x"], [None, 3, "x"]]),
                     ([("a", INT), ("b", INT), ("v", TEXT)], [[None, 1, "x"], [None, 1, "y"]]), ["a", "b"])
    record = run(case, max_examples=2)
    assert record["rows"]["null_key_rows"] == {"before": 3, "after": 2}
    assert len(record["examples"]["null_key_before"]) == 3 and len(record["examples"]["null_key_after"]) == 1


def test_a_column_that_is_null_on_both_sides_is_unchanged():
    record = go(case_of("eng-nullval", [[1, None], [2, "x"]], [[1, None], [2, "x"]]))
    assert record["changed"] == {"v": 0} and record["outcome"] == "identical"


# --- inputs ------------------------------------------------------------------------------------------------------------------------

def test_a_retyped_key_is_accepted_within_a_comparable_class_and_refused_across_classes():
    ok = go(make_case("eng-key-retype", ([("id", "int4"), ("v", TEXT)], [[1, "a"]]), ([("id", "int8"), ("v", TEXT)], [[1, "a"]]), ["id"]))
    assert ok["rows"]["paired"] == 1 and ok["schema"]["retyped"][0]["column"] == "id"
    bad = make_case("eng-key-bad", ([("id", "int4")], [[1]]), ([("id", TEXT)], [["1"]]), ["id"])
    with pytest.raises(EngineError) as caught:
        run(bad)
    assert (caught.value.role, caught.value.code) == ("key", "incomparable_type")


@pytest.mark.parametrize(("key", "exclude", "role", "code"), [
    ([], (), "key", "empty"), (["id", "id"], (), "key", "duplicate_column"), (["nope"], (), "key", "missing_column"),
    (["id"], ["nope"], "exclude", "unknown_column"), (["d"], (), "key", "unsupported_type"), (["id"], ["id"], "exclude", "key_column"),
])
def test_bad_inputs_are_errors_naming_the_role_and_the_rule(key, exclude, role, code):
    case = make_case("eng-inputs", ([("id", INT), ("d", "jsonb")], [[1, "{}"]]), ([("id", INT), ("d", "jsonb")], [[1, "{}"]]), ["id"])
    before, after = load(case)
    with connect("diff_reader") as reader, pytest.raises(EngineError) as caught:
        compare.compare(reader, before, after, key, exclude)
    assert (caught.value.role, caught.value.code) == (role, code) and str(caught.value) == f"{role}: {code}"


def test_a_key_column_on_one_side_only_is_an_error():
    case = make_case("eng-keyside", ([("id", INT), ("k", INT)], [[1, 1]]), ([("id", INT)], [[1]]), ["id"])
    before, after = load(case)
    with connect("diff_reader") as reader, pytest.raises(EngineError) as caught:
        compare.compare(reader, before, after, ["k"])
    assert (caught.value.role, caught.value.code) == ("key", "missing_column")


def test_the_connection_must_be_autocommit_so_the_engine_owns_its_transaction():
    case = case_of("eng-auto", [[1, "a"]], [[1, "a"]])
    before, after = load(case)
    with connect("diff_reader", autocommit=False) as reader, pytest.raises(EngineError) as caught:
        compare.compare(reader, before, after, ["id"])
    assert (caught.value.role, caught.value.code) == ("connection", "autocommit_required")


# --- no value in an error ---------------------------------------------------------------------------------------------------------

CANARY = "canary-3a9f"


def test_no_error_carries_a_name_or_a_value_the_caller_supplied():
    case = make_case("eng-canary", ([("id", INT), (CANARY + "_col", TEXT)], [[1, CANARY + "_value"]]),
                     ([("id", INT), (CANARY + "_col", TEXT)], [[1, CANARY + "_value"]]), ["id"])
    before, after = load(case)
    attempts = [
        lambda r: compare.compare(r, ("eng-canary", CANARY + "_missing"), after, ["id"]),
        lambda r: compare.compare(r, (CANARY + "_schema", "before"), after, ["id"]),
        lambda r: compare.compare(r, before, after, [CANARY + "_nokey"]),
        lambda r: compare.compare(r, before, after, ["id"], [CANARY + "_noexclude"]),
        lambda r: compare.compare(r, before, after, [CANARY + "_col"], [CANARY + "_col"]),
    ]
    for attempt in attempts:
        with connect("diff_reader") as reader, pytest.raises(EngineError) as caught:
            attempt(reader)
        assert CANARY not in str(caught.value) and CANARY not in repr(caught.value) and caught.value.__cause__ is None


def test_a_privilege_error_is_permission_denied_with_no_name_in_it():
    with connect("fixture_loader") as loader:
        loader.execute("DROP SCHEMA IF EXISTS eng_closed CASCADE")
        loader.execute("CREATE SCHEMA eng_closed")
        loader.execute("CREATE TABLE eng_closed.t (id int4, v text)")
        loader.execute("REVOKE ALL ON eng_closed.t FROM diff_reader")
    try:
        with connect("diff_reader") as reader, pytest.raises(EngineError) as caught:
            compare.compare(reader, ("eng_closed", "t"), ("eng_closed", "t"), ["id"])
        assert (caught.value.role, caught.value.code) == ("database", "permission_denied") and "eng_closed" not in str(caught.value)
    finally:
        with connect("fixture_loader") as loader:
            loader.execute("DROP SCHEMA eng_closed CASCADE")


# --- examples and values ----------------------------------------------------------------------------------------------------------

def test_the_example_cap_limits_each_kind_and_zero_gives_counts_with_no_keys():
    rows = [[i, "a"] for i in range(1, 8)]
    changed = [[i, "b"] for i in range(1, 8)]
    case = case_of("eng-cap", rows, changed)
    assert go(case, max_examples=3)["examples"]["changed"]["v"] == [["1"], ["2"], ["3"]]
    zero = go(case, max_examples=0)
    assert zero["changed"] == {"v": 7} and zero["examples"]["changed"]["v"] == [] and zero["examples"]["only_before"] == []


def test_values_are_given_only_when_asked_and_are_rendered_under_fixed_settings():
    case = make_case("eng-values", ([("id", INT), ("t", "timestamptz"), ("f", "float8"), ("b", "bytea")],
                                    [[1, "2026-01-02T08:34:05.5+05:30", 0.1, {"hex": "00ff"}]]),
                     ([("id", INT), ("t", "timestamptz"), ("f", "float8"), ("b", "bytea")],
                      [[1, "2026-01-02T03:04:06+00:00", {"float": "NaN"}, {"hex": "ff00"}]]), ["id"])
    hidden = go(case)
    assert "changed_values" not in hidden["examples"] and "0.1" not in str(hidden) and "ff00" not in str(hidden)
    shown = go(case, show_values=True)["examples"]["changed_values"]
    assert shown["t"] == [{"key": ["1"], "before": "2026-01-02 03:04:05.5+00", "after": "2026-01-02 03:04:06+00"}]
    assert shown["f"] == [{"key": ["1"], "before": "0.1", "after": "NaN"}]
    assert shown["b"] == [{"key": ["1"], "before": "\\x00ff", "after": "\\xff00"}]


def test_a_name_with_quotes_dots_unicode_and_reserved_words_is_resolved_through_the_identifier_parser():
    for text, schema, relation in (('"a""b"."c.d"', 'a"b', "c.d"), ('"select"."table"', "select", "table"), ("Public.Booking", "public", "booking")):
        assert identifiers.parse_relation(text) == (schema, relation)


# --- the snapshot, the role's defaults and the session ---------------------------------------------------------------------------

def test_rows_committed_by_another_session_between_the_engines_statements_are_not_seen():
    case = case_of("eng-snap", [[1, "a"], [2, "b"]], [[1, "a"], [2, "b"]])
    before, after = load(case)

    def writer():
        with connect("fixture_loader") as other:
            other.execute(sql.SQL("INSERT INTO {}.{} VALUES (3, 'late')").format(sql.Identifier(after[0]), sql.Identifier(after[1])))

    with connect("diff_reader") as reader:
        record = compare.compare(reader, before, after, ["id"], _hooks={"after_catalog": writer})
    assert record["rows"]["after"] == 2 and record["rows"]["only_after"] == 0 and record["outcome"] == "identical"
    with connect("diff_reader") as reader:
        assert compare.compare(reader, before, after, ["id"])["rows"]["only_after"] == 1       # a new run sees it


def alter(connection, statement):
    connection.execute("BEGIN READ WRITE")
    connection.execute(statement)
    connection.execute("COMMIT")


def test_the_engine_sets_its_own_session_settings_and_does_not_depend_on_the_roles_defaults():
    case = make_case("eng-defaults", ([("id", INT), ("t", "timestamptz"), ("f", "float8")], [[1, "2026-01-02T08:34:05+05:30", 0.1], [2, "2026-01-02T00:00:00+00:00", 0.2]]),
                     ([("id", INT), ("t", "timestamptz"), ("f", "float8")], [[1, "2026-01-02T03:04:05+00:00", 0.1], [2, "2026-01-02T00:00:00+00:00", 0.3]]), ["id"])
    base = go(case, show_values=True)
    with connect("diff_reader") as reader:
        saved = {n: reader.execute(f"SHOW {n}").fetchone()[0] for n in ("default_transaction_read_only", "statement_timeout", "TimeZone",
                                                                        "DateStyle", "extra_float_digits", "bytea_output")}
        try:
            for name, value in (("default_transaction_read_only", "off"), ("statement_timeout", "0"), ("TimeZone", "Asia/Kolkata"),
                                ("DateStyle", "German, DMY"), ("extra_float_digits", "-3"), ("bytea_output", "escape")):
                alter(reader, f"ALTER ROLE diff_reader SET \"{name}\" = '{value}'")
            with connect("diff_reader") as changed:
                assert changed.execute("SHOW TimeZone").fetchone() == ("Asia/Kolkata",)
                before, after = load(case)
                assert compare.compare(changed, before, after, ["id"], show_values=True) == base
        finally:
            for name, value in saved.items():
                alter(reader, f"ALTER ROLE diff_reader SET \"{name}\" = '{value}'")


def test_the_engines_transaction_is_repeatable_read_and_read_only_and_ends():
    case = case_of("eng-tx", [[1, "a"]], [[1, "a"]])
    before, after = load(case)
    seen = {}

    with connect("diff_reader") as reader:
        compare.compare(reader, before, after, ["id"], _hooks={"after_catalog": lambda: seen.update(
            level=reader.execute("SHOW transaction_isolation").fetchone()[0], ro=reader.execute("SHOW transaction_read_only").fetchone()[0])})
        assert reader.info.transaction_status.name == "IDLE"
    assert seen == {"level": "repeatable read", "ro": "on"}


def test_the_session_time_zone_of_the_connection_does_not_change_the_result():
    case = make_case("eng-tz", ([("id", INT), ("t", "timestamptz")], [[1, "2026-01-02T03:04:05+00:00"]]),
                     ([("id", INT), ("t", "timestamptz")], [[1, "2026-01-02T08:34:05+05:30"]]), ["id"])
    before, after = load(case)
    answers = []
    for zone in ("UTC", "Asia/Kolkata", "America/Los_Angeles"):
        with psycopg.connect(user="diff_reader", autocommit=True, options=f"-c TimeZone={zone}") as reader:
            answers.append(compare.compare(reader, before, after, ["id"]))
    assert answers[0] == answers[1] == answers[2] and answers[0]["outcome"] == "identical"


# --- the deadline -------------------------------------------------------------------------------------------------------------------

def slow_statements(label):
    """A hook that makes every engine statement take 0.6 s more: a view that sleeps would be volatile, and a volatile view is
    opaque (decision 0007), so the time is spent here, before each data statement."""
    time.sleep(0.6)


def slow_relations(rows=1, extra_column=False):
    """`before` is a view of `base`; with the `statement` hook each statement fits a 1 s deadline and two together do not."""
    with connect("fixture_loader") as loader:
        loader.execute("DROP SCHEMA IF EXISTS eng_slow CASCADE")
        loader.execute("CREATE SCHEMA eng_slow")
        loader.execute("CREATE TABLE eng_slow.base (id int4, v text)")
        loader.execute("INSERT INTO eng_slow.base SELECT g, 'x' FROM generate_series(1, %s) g", [rows])
        extra = ", 1 AS extra" if extra_column else ""
        loader.execute(f"CREATE VIEW eng_slow.before_v AS SELECT id, v{extra} FROM eng_slow.base")
    return ("eng_slow", "before_v"), ("eng_slow", "base")


@pytest.fixture
def slow():
    yield slow_relations()
    with connect("fixture_loader") as loader:
        loader.execute("DROP SCHEMA IF EXISTS eng_slow CASCADE")


def test_ae6_a_comparison_over_its_time_limit_is_incomplete_with_the_time_out_reason_and_no_final_counts(slow):
    before, after = slow
    started = time.monotonic()
    with connect("diff_reader") as reader:
        record = compare.compare(reader, before, after, ["id"], timeout=1.0, _hooks={"statement": slow_statements})
    assert time.monotonic() - started < 5
    assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("incomplete", 2, False, True)
    assert {"code": "timed_out"} in record["not_compared"]
    assert record["rows"] is None and record["changed"] is None and record["examples"] is None


def test_the_deadline_is_for_the_whole_run_not_for_each_statement(slow):
    """Each statement alone takes about 0.6 s and fits 1 s; a deadline reset at every statement would let the run finish."""
    before, after = slow
    with connect("diff_reader") as reader:
        assert compare.compare(reader, before, after, ["id"], timeout=60.0, _hooks={"statement": slow_statements})["timed_out"] is False
        assert compare.compare(reader, before, after, ["id"], timeout=1.0, _hooks={"statement": slow_statements})["timed_out"] is True


def test_a_known_schema_difference_outranks_the_time_out_in_the_exit_code():
    before, after = slow_relations(extra_column=True)
    try:
        with connect("diff_reader") as reader:
            record = compare.compare(reader, before, after, ["id"], timeout=1.0, _hooks={"statement": slow_statements})
        assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("different", 1, False, True)
        assert record["schema"]["removed"] == ["extra"]
    finally:
        with connect("fixture_loader") as loader:
            loader.execute("DROP SCHEMA IF EXISTS eng_slow CASCADE")


def test_a_statement_that_is_still_running_when_the_deadline_comes_is_cancelled(slow):
    """The statement itself, not only the gap between statements: a view that needs minutes (built-ins only, so it is not opaque)."""
    before, after = slow
    with connect("fixture_loader") as loader:
        loader.execute("CREATE VIEW eng_slow.heavy AS SELECT id, v FROM eng_slow.base WHERE (SELECT count(*) FROM generate_series(1, 2000000000)) > 0")
    started = time.monotonic()
    with connect("diff_reader") as reader:
        record = compare.compare(reader, ("eng_slow", "heavy"), after, ["id"], timeout=1.5)
        assert reader.info.transaction_status.name == "IDLE"
    assert time.monotonic() - started < 8
    assert (record["outcome"], record["exit"], record["timed_out"], record["rows"]) == ("incomplete", 2, True, None)


def test_a_relation_that_runs_out_of_time_does_not_leave_the_connection_in_a_transaction(slow):
    before, after = slow
    with connect("diff_reader") as reader:
        compare.compare(reader, before, after, ["id"], timeout=1.0, _hooks={"statement": slow_statements})
        assert reader.info.transaction_status.name == "IDLE" and reader.execute("SELECT 1").fetchone() == (1,)


# --- relations of other kinds and size -------------------------------------------------------------------------------------------

def test_views_materialized_views_and_partitioned_tables_are_compared():
    with connect("fixture_loader") as loader:
        loader.execute("DROP SCHEMA IF EXISTS eng_kinds CASCADE")
        loader.execute("CREATE SCHEMA eng_kinds")
        loader.execute("CREATE TABLE eng_kinds.p (id int4, v text) PARTITION BY RANGE (id)")
        loader.execute("CREATE TABLE eng_kinds.p1 PARTITION OF eng_kinds.p FOR VALUES FROM (0) TO (100)")
        loader.execute("INSERT INTO eng_kinds.p VALUES (1, 'a'), (2, 'b')")
        loader.execute("CREATE TABLE eng_kinds.t (id int4, v text)")
        loader.execute("INSERT INTO eng_kinds.t VALUES (1, 'a'), (2, 'c')")
        loader.execute("CREATE VIEW eng_kinds.v AS SELECT * FROM eng_kinds.t")
        loader.execute("CREATE MATERIALIZED VIEW eng_kinds.m AS SELECT * FROM eng_kinds.t")
    try:
        with connect("diff_reader") as reader:
            for after in ("v", "m", "t"):
                record = compare.compare(reader, ("eng_kinds", "p"), ("eng_kinds", after), ["id"])
                assert (record["changed"], record["rows"]["paired"]) == ({"v": 1}, 2)
            assert compare.compare(reader, ("eng_kinds", "t"), ("eng_kinds", "m"), ["id"])["outcome"] == "identical"
    finally:
        with connect("fixture_loader") as loader:
            loader.execute("DROP SCHEMA eng_kinds CASCADE")


def test_twenty_thousand_rows_with_a_known_set_of_differences_are_counted_exactly():
    with connect("fixture_loader") as loader:
        loader.execute("DROP SCHEMA IF EXISTS eng_big CASCADE")
        loader.execute("CREATE SCHEMA eng_big")
        loader.execute("CREATE TABLE eng_big.a (id int4, v int4, t text)")
        loader.execute("CREATE TABLE eng_big.b (id int4, v int4, t text)")
        loader.execute("INSERT INTO eng_big.a SELECT g, g, 'x' || g FROM generate_series(1, 20000) g")
        loader.execute("INSERT INTO eng_big.b SELECT g, CASE WHEN g % 1000 = 0 THEN -g ELSE g END, 'x' || g FROM generate_series(1, 20000) g")
        loader.execute("DELETE FROM eng_big.b WHERE id > 19990")                          # 10 keys only before
        loader.execute("INSERT INTO eng_big.b SELECT g, 0, 'new' FROM generate_series(20001, 20005) g")   # 5 only after
        loader.execute("UPDATE eng_big.b SET t = 'y' WHERE id IN (1, 2, 3)")
    try:
        with connect("diff_reader") as reader:
            record = compare.compare(reader, ("eng_big", "a"), ("eng_big", "b"), ["id"], max_examples=2)
        rows = record["rows"]
        assert (rows["before"], rows["after"], rows["paired"], rows["only_before"], rows["only_after"]) == (20000, 19995, 19990, 10, 5)
        assert record["changed"] == {"t": 3, "v": 19} and rows["changed"] == 22 and rows["unchanged"] == 19990 - 22
        assert record["examples"]["only_before"] == [["19991"], ["19992"]] and record["examples"]["changed"]["v"] == [["1000"], ["2000"]]
    finally:
        with connect("fixture_loader") as loader:
            loader.execute("DROP SCHEMA eng_big CASCADE")
