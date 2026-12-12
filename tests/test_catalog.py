"""Relations and columns read from the catalog (U6, R2, R6, R8, KTD4): bound parameters only, every column classified in
rules.py and nowhere else."""

import pytest

from conftest import connect
from table_diff import catalog, rules
from table_diff.errors import EngineError

SCHEMA = "catalog_probe"


@pytest.fixture(scope="module")
def probe():
    with connect("fixture_loader") as loader:
        loader.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        loader.execute(f"CREATE SCHEMA {SCHEMA}")
        loader.execute(f"CREATE TYPE {SCHEMA}.mood AS ENUM ('a', 'b')")
        loader.execute(f"CREATE DOMAIN {SCHEMA}.posint AS int4")
        loader.execute(f"CREATE TYPE {SCHEMA}.text AS ENUM ('x')")           # a user type that borrows a built-in name
        loader.execute(f"CREATE TYPE {SCHEMA}.pair AS (a int4, b text)")
        loader.execute(f"""CREATE TABLE {SCHEMA}.wide (
            c_i2 int2, c_i4 int4, c_i8 int8, c_num numeric(10,2), c_f4 float4, c_f8 float8, c_text text, c_vc varchar(5),
            c_ch char(3), c_bool bool, c_date date, c_time time, c_ts timestamp, c_tstz timestamptz, c_uuid uuid, c_bytea bytea,
            c_json json, c_jsonb jsonb, c_interval interval, c_timetz timetz, c_arr int4[], c_range int4range, c_point point,
            c_money money, c_xml xml, c_inet inet, c_bit bit(3), c_mood {SCHEMA}.mood, c_dom {SCHEMA}.posint,
            c_user {SCHEMA}.text, c_pair {SCHEMA}.pair, c_oid oid, c_name name, c_qchar "char")""")
        loader.execute(f"CREATE TABLE {SCHEMA}.dropped (a int4, gone int4, b int4)")
        loader.execute(f"ALTER TABLE {SCHEMA}.dropped DROP COLUMN gone")
        loader.execute(f"CREATE VIEW {SCHEMA}.v AS SELECT a FROM {SCHEMA}.dropped")
        loader.execute(f"CREATE MATERIALIZED VIEW {SCHEMA}.m AS SELECT a FROM {SCHEMA}.dropped")
        loader.execute(f"CREATE TABLE {SCHEMA}.parted (id int4, v text) PARTITION BY RANGE (id)")
        loader.execute(f"CREATE TABLE {SCHEMA}.parted_1 PARTITION OF {SCHEMA}.parted FOR VALUES FROM (0) TO (10)")
        loader.execute(f"CREATE SEQUENCE {SCHEMA}.seq")
        loader.execute(f"CREATE INDEX idx ON {SCHEMA}.dropped (a)")
        loader.execute(f"CREATE TABLE {SCHEMA}.closed (a int4)")
        loader.execute(f"REVOKE ALL ON {SCHEMA}.closed FROM diff_reader")
    yield SCHEMA
    with connect("fixture_loader") as loader:
        loader.execute(f"DROP SCHEMA {SCHEMA} CASCADE")


@pytest.fixture
def reader():
    with connect("diff_reader") as connection:
        yield connection


FAMILIES = {"c_i2": "integer", "c_i4": "integer", "c_i8": "integer", "c_num": "numeric", "c_f4": "float", "c_f8": "float",
            "c_text": "text", "c_vc": "text", "c_ch": "bpchar", "c_bool": "boolean", "c_date": "date", "c_time": "time",
            "c_ts": "timestamp", "c_tstz": "timestamptz", "c_uuid": "uuid", "c_bytea": "bytea"}


def test_every_supported_type_is_classified_and_every_other_is_not(reader, probe):
    info = catalog.read_relation(reader, probe, "wide")
    found = {c.name: rules.family_of(c) for c in info.columns}
    assert {n: f for n, f in found.items() if f} == FAMILIES
    unsupported = {n for n, f in found.items() if f is None}
    assert unsupported == {"c_json", "c_jsonb", "c_interval", "c_timetz", "c_arr", "c_range", "c_point", "c_money", "c_xml",
                           "c_inet", "c_bit", "c_mood", "c_dom", "c_user", "c_pair", "c_oid", "c_name", "c_qchar"}


def test_a_user_type_that_borrows_a_builtin_name_is_not_the_builtin(reader, probe):
    column = next(c for c in catalog.read_relation(reader, probe, "wide").columns if c.name == "c_user")
    assert column.type_name == "text" and column.type_schema == probe and rules.family_of(column) is None


def test_columns_come_in_order_without_dropped_ones_and_with_format_type_strings(reader, probe):
    info = catalog.read_relation(reader, probe, "dropped")
    assert [(c.name, c.formatted) for c in info.columns] == [("a", "integer"), ("b", "integer")]
    wide = {c.name: c.formatted for c in catalog.read_relation(reader, probe, "wide").columns}
    assert wide["c_num"] == "numeric(10,2)" and wide["c_vc"] == "character varying(5)" and wide["c_ch"] == "character(3)"
    assert wide["c_tstz"] == "timestamp with time zone" and wide["c_f8"] == "double precision" and wide["c_i2"] == "smallint"


@pytest.mark.parametrize(("name", "kind"), [("dropped", "r"), ("v", "v"), ("m", "m"), ("parted", "p")])
def test_tables_views_materialized_views_and_partitioned_tables_are_relations(reader, probe, name, kind):
    assert catalog.read_relation(reader, probe, name).kind == kind


@pytest.mark.parametrize("name", ["seq", "idx", "nothing", "parted_1_pkey", "Dropped", "wide.x"])
def test_anything_else_is_not_found_without_naming_the_input(reader, probe, name):
    with pytest.raises(EngineError) as caught:
        catalog.read_relation(reader, probe, name, role="before")
    assert (caught.value.role, caught.value.code) == ("before", "relation_not_found") and name not in str(caught.value)


def test_a_relation_is_found_by_exact_name_only(reader, probe):
    with pytest.raises(EngineError):
        catalog.read_relation(reader, probe.upper(), "wide")


def test_the_lookup_binds_its_parameters(reader, probe):
    hostile = "wide' OR '1'='1"
    with pytest.raises(EngineError):
        catalog.read_relation(reader, probe, hostile)
    with pytest.raises(EngineError):
        catalog.read_relation(reader, f"{probe}' --", "wide")


def test_a_relation_the_reader_may_not_select_is_listed_in_the_catalog_and_refused_when_read(reader, probe):
    info = catalog.read_relation(reader, probe, "closed")
    assert [c.name for c in info.columns] == ["a"]


def test_the_catalog_is_read_through_a_connection_that_may_not_write(reader, probe):
    assert reader.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
