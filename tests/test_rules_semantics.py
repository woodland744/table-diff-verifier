"""The rules checked by PostgreSQL itself (KTD10, U6), as `diff_reader` over TCP.

docs/comparison-rules.md, the hand-written expectations, the replay and the engine all follow one reading of the manual. This
file is the check that reading does not make about itself: each rule, and each trap the rule exists for, is a raw SQL
statement whose answer comes from the database. A planted wrong rule fails here, not only in a comparison of two files."""

import pytest
import psycopg

from conftest import connect


@pytest.fixture(scope="module")
def db():
    with connect("diff_reader") as connection:
        yield connection


def one(db, sql):
    return db.execute(sql).fetchone()[0]


# --- equality of numbers ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("sql", [
    "SELECT 1.0::numeric = 1.00::numeric",                            # scale is display, not value
    "SELECT 1::numeric = 1.000::numeric",
    "SELECT 5::int4::numeric = 5.00::numeric",                        # a retype through numeric
    "SELECT 9007199254740993::int8::numeric = 9007199254740993::numeric",
    "SELECT 'NaN'::numeric = 'NaN'::numeric",                         # numeric NaN equals itself
    "SELECT 'NaN'::float8 = 'NaN'::float8",                           # PostgreSQL treats NaN as equal
    "SELECT '-0'::float8 = 0::float8",                                # -0 and 0 are equal
    "SELECT 'Infinity'::float8 = 'Infinity'::float8",
])
def test_these_numbers_are_equal(db, sql):
    assert one(db, sql) is True


def test_float4_and_float8_of_the_same_decimal_literal_are_different_numbers(db):
    """Why float4 to float8 is not a comparable retype: the widened real is not the double of the same decimal."""
    assert one(db, "SELECT 1.1::float4 = 1.1::float8") is False


def test_float4_widened_to_float8_is_not_the_same_number(db):
    assert one(db, "SELECT 1.1::float4::float8 = 1.1::float8") is False


# --- NULL ------------------------------------------------------------------------------------------------------------------

def test_null_is_equal_to_null_only_under_is_not_distinct_from(db):
    assert one(db, "SELECT NULL::int4 = NULL::int4") is None
    assert one(db, "SELECT NULL::int4 IS NOT DISTINCT FROM NULL::int4") is True
    assert one(db, "SELECT NULL::int4 IS DISTINCT FROM 1") is True
    assert one(db, "SELECT 'x'::text IS DISTINCT FROM NULL") is True


def test_the_empty_string_is_not_null(db):
    assert one(db, "SELECT '' IS DISTINCT FROM NULL::text") is True
    assert one(db, "SELECT '' IS NULL") is False


# --- text -------------------------------------------------------------------------------------------------------------------

def test_trailing_spaces_are_significant_in_text_and_varchar_and_not_in_char(db):
    assert one(db, "SELECT 'a'::text = 'a '::text") is False
    assert one(db, "SELECT 'a'::varchar(5) = 'a '::varchar(5)") is False
    assert one(db, "SELECT 'a'::char(3) = 'a  '::char(3)") is True
    assert one(db, "SELECT ('a '::text)::char(3) = 'a'::char(3)") is True
    assert one(db, "SELECT 'a'::char(3) COLLATE \"C\" = 'a  '::char(3) COLLATE \"C\"") is True


def test_a_nondeterministic_collation_calls_different_bytes_equal_and_c_does_not(loader, db):
    loader.execute("DROP SCHEMA IF EXISTS sem_probe CASCADE")
    loader.execute("CREATE SCHEMA sem_probe")
    loader.execute("CREATE COLLATION sem_probe.ci (provider = icu, locale = 'und-u-ks-level2', deterministic = false)")
    try:
        assert one(db, "SELECT 'A' COLLATE sem_probe.ci = 'a' COLLATE sem_probe.ci") is True
        assert one(db, "SELECT 'A' COLLATE \"C\" = 'a' COLLATE \"C\"") is False
        assert one(db, "SELECT 'A' COLLATE sem_probe.ci IS NOT DISTINCT FROM 'a' COLLATE sem_probe.ci") is True
        assert one(db, "SELECT ('A' COLLATE sem_probe.ci) COLLATE \"C\" = 'a'") is False       # an explicit collation wins
    finally:
        loader.execute("DROP SCHEMA sem_probe CASCADE")


def test_c_collation_compares_bytes_and_unicode_is_not_normalised(db):
    composed, decomposed = "'é'", "'é'"
    assert one(db, f"SELECT {composed} COLLATE \"C\" = {decomposed} COLLATE \"C\"") is False
    assert one(db, f"SELECT {composed} = {decomposed}") is False                       # the default deterministic collation too
    assert one(db, "SELECT 'B' COLLATE \"C\" < 'a' COLLATE \"C\"") is True           # byte order, not locale order


# --- time -------------------------------------------------------------------------------------------------------------------

def test_one_instant_in_two_zones_is_one_timestamptz_whatever_the_session_zone(db):
    for zone in ("UTC", "Asia/Kolkata", "America/Los_Angeles"):
        db.execute("BEGIN")
        db.execute(f"SET LOCAL TimeZone = '{zone}'")
        assert one(db, "SELECT '2026-01-02 03:04:05+00'::timestamptz = '2026-01-02 08:34:05+05:30'::timestamptz") is True
        assert one(db, "SELECT '2026-01-02 03:04:05+00'::timestamptz = '2026-01-02 03:04:06+00'::timestamptz") is False
        db.execute("ROLLBACK")


def test_timestamp_without_zone_ignores_an_offset_and_compares_as_written(db):
    assert one(db, "SELECT '2026-01-02 03:04:05+05:30'::timestamp = '2026-01-02 03:04:05'::timestamp") is True
    assert one(db, "SELECT '2026-01-02 03:04:05'::timestamp = '2026-01-02 08:34:05'::timestamp") is False


def test_timestamp_to_timestamptz_depends_on_the_session_zone_which_is_why_it_is_not_compared(db):
    answers = set()
    for zone in ("UTC", "Asia/Kolkata"):
        db.execute("BEGIN")
        db.execute(f"SET LOCAL TimeZone = '{zone}'")
        answers.add(one(db, "SELECT '2026-01-02 03:04:05'::timestamp::timestamptz = '2026-01-02 03:04:05+00'::timestamptz"))
        db.execute("ROLLBACK")
    assert answers == {True, False}


# --- other supported types ----------------------------------------------------------------------------------------------------

def test_uuid_equality_ignores_the_case_of_the_input_and_bytea_is_bytewise(db):
    assert one(db, "SELECT 'ABCDEF00-0000-0000-0000-000000000001'::uuid = 'abcdef00-0000-0000-0000-000000000001'::uuid") is True
    assert one(db, "SELECT '\\x00ff'::bytea = '\\x00ff'::bytea") is True
    assert one(db, "SELECT '\\x00ff'::bytea = '\\x00fe'::bytea") is False
    assert one(db, "SELECT '\\x'::bytea IS DISTINCT FROM NULL::bytea") is True


# --- the types the tool refuses to rely on ----------------------------------------------------------------------------------------

def test_json_has_no_equality_operator_at_all(db):
    with pytest.raises(psycopg.errors.UndefinedFunction):
        db.execute("SELECT '{}'::json = '{}'::json")


def test_jsonb_equality_decides_what_the_same_document_is(db):
    assert one(db, "SELECT '{\"a\": 1, \"b\": 2}'::jsonb = '{\"b\": 2, \"a\": 1}'::jsonb") is True       # key order ignored
    assert one(db, "SELECT '{\"a\": 1.0}'::jsonb = '{\"a\": 1}'::jsonb") is True                       # and numeric scale


def test_interval_equality_is_not_what_a_reviewer_means(db):
    assert one(db, "SELECT '1 month'::interval = '30 days'::interval") is True
    assert one(db, "SELECT '1 day'::interval = '24 hours'::interval") is True


def test_timetz_breaks_the_tie_between_equal_instants_by_zone_so_it_is_not_a_value_a_reviewer_means(db):
    """The manual's own surprise: the same moment of the day written in two zones is not equal, and the same wall time in the
    same zone is. Whichever way a reviewer reads it, the type is refused rather than guessed at."""
    assert one(db, "SELECT '10:00:00+00'::timetz = '11:00:00+01'::timetz") is False
    assert one(db, "SELECT '10:00:00+00'::timetz = '10:00:00+00'::timetz") is True


def test_an_array_of_nulls_equals_itself_under_equality_but_an_element_wise_view_would_not(db):
    assert one(db, "SELECT ARRAY[1, NULL]::int4[] = ARRAY[1, NULL]::int4[]") is True


# --- identifiers: PostgreSQL's own folding is the arbiter of the parser ---------------------------------------------------------

@pytest.mark.parametrize("name", ["Booking", "BOOKING", "booking", "ÀB", "ΣΧΉΜΑ", "Ключ", "a$B", "_X1"])
def test_unquoted_names_fold_as_the_parser_says(loader, name):
    from table_diff.identifiers import parse_column

    loader.execute("DROP SCHEMA IF EXISTS fold_probe CASCADE")
    loader.execute("CREATE SCHEMA fold_probe")
    try:
        loader.execute(f"CREATE TABLE fold_probe.{name} (x int)")                  # the name exactly as a user would type it
        found = loader.execute("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                               "WHERE n.nspname = 'fold_probe'").fetchone()[0]
        assert found == parse_column(name)
    finally:
        loader.execute("DROP SCHEMA fold_probe CASCADE")


def test_quoted_names_are_kept_exactly(loader):
    from table_diff.identifiers import parse_column

    loader.execute("DROP SCHEMA IF EXISTS fold_probe CASCADE")
    loader.execute("CREATE SCHEMA fold_probe")
    try:
        loader.execute('CREATE TABLE fold_probe."Mixed ""Case"".x" (x int)')
        found = loader.execute("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                               "WHERE n.nspname = 'fold_probe'").fetchone()[0]
        assert found == parse_column('"Mixed ""Case"".x"') == 'Mixed "Case".x'
    finally:
        loader.execute("DROP SCHEMA fold_probe CASCADE")
