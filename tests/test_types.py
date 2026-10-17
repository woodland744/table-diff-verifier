"""Round 5 (decision 0008): the types a view's stored rule reaches. A view can turn a value of any type into compared text by an
I/O coercion (`e::text`), and the type's output function may read the live catalog (an enum's labels, a reg* type's names) and not
the snapshot. So every type the rule reaches, `:vartype` included, is resolved through domain base types, array elements, range
subtypes and composite attributes, and is transparent only if it is a pg_catalog type whose input and output functions are
immutable or on a short audited list; anything else is opaque (class `type`, or `reg_type` for a reg* type matched by oid).

Each race test is forced (a hook runs after the locks, no timing): every committed state of the two relations differs, the
test checks the final committed state itself, and asserts the exact outcome."""

import pytest

from conftest import connect
from table_diff import catalog, compare
from table_diff.errors import EngineError
from test_closure import ddl

SCHEMA = "types"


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


def run(before, after, hooks=None, key=("id",), **options):
    with connect("diff_reader") as reader:
        return compare.compare(reader, (SCHEMA, before), (SCHEMA, after), list(key), _hooks=hooks, **options)


def opaque_items(record):
    return [item for item in record["not_compared"] if item["code"] == "opaque_dependency"]


def refused(record, side, kind):
    """The run was not read at all: incomplete, exit 2, and the only reason is this class on this side."""
    assert (record["outcome"], record["exit"], record["complete"], record["rows"], record["examples"]) == ("incomplete", 2, False, None, None), record
    assert record["not_compared"] == [{"code": "opaque_dependency", "side": side, "class": kind}], record["not_compared"]


def final_state(sql):
    with connect("fixture_loader") as connection:
        return connection.execute(sql).fetchone()


# --- the reviewer's two inputs, forced -----------------------------------------------------------------------------------------------

def test_an_enum_shown_as_text_by_a_view_is_opaque_and_a_label_rename_in_the_window_cannot_give_identical(loader):
    """Every committed state differs: 'a' against 'b', then 'c' against 'b' (the update), then 'c' against 'b' (the rename)."""
    build(loader, "CREATE TYPE types.e AS ENUM ('a', 'c')", "CREATE TABLE types.eb (id int, e types.e)", "INSERT INTO types.eb VALUES (1, 'a')",
          "CREATE VIEW types.ev AS SELECT id, e::text AS v FROM types.eb", "CREATE TABLE types.eref (id int, v text)", "INSERT INTO types.eref VALUES (1, 'b')")
    hook = lambda: ddl("UPDATE types.eb SET e = 'c' WHERE id = 1", "ALTER TYPE types.e RENAME VALUE 'a' TO 'b'")  # noqa: E731
    record = run("ev", "eref", {"after_catalog": hook})
    assert final_state("SELECT (SELECT v FROM types.ev WHERE id = 1), (SELECT v FROM types.eref WHERE id = 1)") == ("c", "b")
    refused(record, "before", "type")


def test_a_regclass_array_shown_as_text_by_a_view_is_opaque_and_renames_in_the_window_cannot_give_identical(loader):
    build(loader, "CREATE TABLE types.x1 (z int)", "CREATE TABLE types.x2 (z int)", "CREATE TABLE types.y (z int)",
          "CREATE TABLE types.rb (id int, r regclass[])", "INSERT INTO types.rb VALUES (1, ARRAY['types.x1'::regclass])",
          "CREATE VIEW types.rv AS SELECT id, r::text AS v FROM types.rb", "CREATE TABLE types.rref (id int, v text)",
          "INSERT INTO types.rref VALUES (1, '{types.x2}')")
    hook = lambda: ddl("UPDATE types.rb SET r = ARRAY['types.y'::regclass] WHERE id = 1", "ALTER TABLE types.x2 RENAME TO x9",  # noqa: E731
                       "ALTER TABLE types.x1 RENAME TO x2")
    record = run("rv", "rref", {"after_catalog": hook})
    assert final_state("SELECT (SELECT v FROM types.rv WHERE id = 1), (SELECT v FROM types.rref WHERE id = 1)") == ("{types.y}", "{types.x2}")
    refused(record, "before", "reg_type")


# --- the same class of input, through every container ------------------------------------------------------------------------------

CONTAINERS = {   # name: (extra statements, the column of the table, the view's expression, the class)
    "domain over an enum": (("CREATE DOMAIN types.de AS types.e",), "d types.de", "d::text", "type"),
    "array of an enum": ((), "e types.e[]", "e::text", "type"),
    "composite with an enum": (("CREATE TYPE types.ce AS (n int, e types.e)",), "c types.ce", "c::text", "type"),
    "range over a user type": (("CREATE TYPE types.re AS RANGE (subtype = int4)",), "r types.re", "r::text", "type"),
    "domain over a regclass array": (("CREATE DOMAIN types.dr AS regclass[]",), "d types.dr", "d::text", "reg_type"),
    "composite with a regclass": (("CREATE TYPE types.cr AS (n int, r regclass)",), "c types.cr", "c::text", "reg_type"),
    "a regtype": ((), "r regtype", "r::text", "reg_type"),
    "money, whose output reads lc_monetary": ((), "m money", "m::text", "type"),
    "an aclitem array": ((), "a aclitem[]", "a::text", "type"),
}


@pytest.mark.parametrize("name", sorted(CONTAINERS))
def test_a_type_that_hides_an_opaque_type_in_a_container_is_opaque(loader, name):
    extra, column, expression, kind = CONTAINERS[name]
    build(loader, "CREATE TYPE types.e AS ENUM ('a', 'c')", *extra, f"CREATE TABLE types.t (id int, {column})",
          f"CREATE VIEW types.v AS SELECT id, {expression} AS v FROM types.t", "CREATE TABLE types.ref (id int, v text)")
    refused(run("v", "ref"), "before", kind)


def test_a_plain_column_of_a_domain_over_a_builtin_type_is_not_opaque(loader):
    """The container is transparent when everything inside it is: nothing in it can read the catalog."""
    build(loader, "CREATE DOMAIN types.dt AS text", "CREATE DOMAIN types.dn AS numeric(10, 2)", "CREATE TABLE types.t (id int, d types.dt, n types.dn[])",
          "INSERT INTO types.t VALUES (1, 'a', ARRAY[1.5])", "CREATE VIEW types.v AS SELECT id, d, n FROM types.t",
          "CREATE TABLE types.ref (id int, d types.dt, n types.dn[])", "INSERT INTO types.ref VALUES (1, 'a', ARRAY[1.5])")
    record = run("v", "ref")
    assert opaque_items(record) == [], record["not_compared"]


def test_a_view_that_passes_an_enum_column_through_is_opaque_the_cost_of_failing_closed(loader):
    """The rule cannot tell a column that is passed through from one that is coerced to text, so it refuses both (decision 0008)."""
    build(loader, "CREATE TYPE types.e AS ENUM ('a', 'c')", "CREATE TABLE types.eb (id int, e types.e)", "INSERT INTO types.eb VALUES (1, 'a')",
          "CREATE VIEW types.ev AS SELECT id, e FROM types.eb", "CREATE TABLE types.ref (id int, e types.e)", "INSERT INTO types.ref VALUES (1, 'a')")
    record = run("ev", "ref")
    assert (record["outcome"], record["complete"], record["rows"]) == ("incomplete", False, None)
    assert opaque_items(record) == [{"code": "opaque_dependency", "side": "before", "class": "type"}]


def test_a_table_with_an_enum_column_is_not_a_view_and_is_still_complete(loader):
    build(loader, "CREATE TYPE types.e AS ENUM ('a', 'c')", "CREATE TABLE types.eb (id int, e types.e, n int)", "INSERT INTO types.eb VALUES (1, 'a', 1)",
          "CREATE TABLE types.ref (id int, e types.e, n int)", "INSERT INTO types.ref VALUES (1, 'a', 1)")
    record = run("eb", "ref")
    assert record["not_compared"] == [{"code": "unsupported_type", "column": "e"}], record["not_compared"]   # the column is not compared; nothing is opaque


BUILTINS = {
    "text, numbers and booleans": "SELECT id, v, v::int AS n, (id > 1) AS b, id::numeric(10, 2) AS d, id::float8 AS f, id::int2 AS s FROM types.t",
    "the date and time family": "SELECT id, now() AS a, now()::date AS b, now()::time AS c, now()::timestamp AS d, now()::timetz AS e, interval '1 day' AS f FROM types.t",
    "arrays and ranges of builtins": "SELECT id, ARRAY[id] AS a, ARRAY[v] AS b, int4range(id, id + 1) AS r, tstzrange(now(), now()) AS s FROM types.t",
    "json, uuid, bytea, inet": "SELECT id, '{}'::jsonb AS j, '{}'::json AS k, gen_random_uuid()::text AS u, '\\x00'::bytea AS y, '10.0.0.1'::inet AS i FROM types.t WHERE false",
    "records shown as text": "SELECT id, ROW(id, v)::text AS r FROM types.t",
}


@pytest.mark.parametrize("name", sorted(BUILTINS))
def test_builtin_types_whose_input_and_output_do_not_read_the_catalog_stay_transparent(loader, name):
    build(loader, "CREATE TABLE types.t (id int, v text)", "INSERT INTO types.t VALUES (1, '1')", f"CREATE VIEW types.v AS {BUILTINS[name]}",
          "CREATE TABLE types.ref (id int, v text)")
    kinds = [item["class"] for item in opaque_items(run("v", "ref"))]
    assert "type" not in kinds and "reg_type" not in kinds, (name, kinds)


def test_the_pg_catalog_types_that_are_not_transparent_are_the_ones_audited():
    """The classification of every pg_catalog type, pinned for the PostgreSQL the tool is pinned to (decision 0008): a type
    whose input or output function is not immutable and is not on the audited list, and the reg* types, by oid."""
    with connect("diff_reader") as reader:
        opaque = sorted(row[0] for row in catalog.pg_catalog_types(reader, transparent=False))
        reg = sorted(row[0] for row in reader.execute("SELECT t.typname::text FROM pg_catalog.pg_type t WHERE t.oid = ANY(%s::oid[])",
                                                      [list(catalog.reg_oids(reader))]))
        stable_but_audited = sorted(row[0] for row in reader.execute(
            "SELECT t.typname::text FROM pg_catalog.pg_type t JOIN pg_catalog.pg_proc p ON p.oid IN (t.typinput, t.typoutput) "
            "WHERE t.typnamespace = 'pg_catalog'::regnamespace AND p.provolatile <> 'i' AND t.typtype IN ('b', 'p', 'r', 'm') "
            "AND p.proname::text = ANY(%s::text[]) AND t.typname::text !~ '^_' GROUP BY 1", [sorted(catalog.AUDITED_IO)]))
    assert reg == sorted(catalog.REG_TYPES)
    assert [name for name in opaque if not name.startswith("_")] == EXPECTED_OPAQUE, [name for name in opaque if not name.startswith("_")]
    assert stable_but_audited == EXPECTED_AUDITED, stable_but_audited


EXPECTED_OPAQUE = ["aclitem", "anyarray", "anycompatiblearray", "anycompatiblemultirange", "anycompatiblerange", "anyenum", "anymultirange",
                   "anyrange", "money", "regclass", "regcollation", "regconfig", "regdictionary", "regnamespace", "regoper", "regoperator",
                   "regproc", "regprocedure", "regrole", "regtype", "xml"]
EXPECTED_AUDITED = ["date", "datemultirange", "daterange", "int4multirange", "int4range", "int8multirange", "int8range", "interval",
                    "nummultirange", "numrange", "record", "time", "timestamp", "timestamptz", "timetz", "tsmultirange", "tsrange",
                    "tstzmultirange", "tstzrange"]


# --- the three round-4 follow-ups that are cheap ---------------------------------------------------------------------------------------

def test_a_materialized_view_input_the_role_cannot_select_is_a_permission_error_like_a_table(loader):
    build(loader, "CREATE TABLE types.t (id int, v text)", "CREATE MATERIALIZED VIEW types.m AS SELECT * FROM types.t", "CREATE TABLE types.ref (id int, v text)",
          "REVOKE SELECT ON types.m FROM diff_reader", "CREATE TABLE types.tt (id int, v text)", "REVOKE SELECT ON types.tt FROM diff_reader")
    for name in ("m", "tt"):
        with pytest.raises(EngineError) as caught:
            run(name, "ref")
        assert (caught.value.role, caught.value.code) == ("database", "permission_denied"), name


def test_a_view_over_a_materialized_view_the_role_cannot_select_stays_not_lockable(loader):
    """Only an input is an error in the input: a member read through a view is a thing the engine cannot guarantee."""
    build(loader, "CREATE TABLE types.t (id int, v text)", "CREATE MATERIALIZED VIEW types.m AS SELECT * FROM types.t", "CREATE VIEW types.vm AS SELECT * FROM types.m",
          "CREATE TABLE types.ref (id int, v text)", "REVOKE SELECT ON types.m FROM diff_reader")
    refused(run("vm", "ref"), "before", "not_lockable")


def test_validation_that_finds_none_of_the_engines_locks_fails_closed(loader, monkeypatch):
    """Behind a pooler the backend pid the client sees is not the server's: the second session would list no locks at all and the
    check would pass vacuously. The pid is read inside the transaction, and the locks of every recorded member must be listed."""
    build(loader, "CREATE TABLE types.t (id int, v text)", "INSERT INTO types.t VALUES (1, 'a')", "CREATE TABLE types.ref (id int, v text)",
          "INSERT INTO types.ref VALUES (1, 'a')")
    assert run("t", "ref")["outcome"] == "identical"
    monkeypatch.setattr(compare.Session, "backend_pid", lambda self: 0, raising=False)
    record = run("t", "ref")
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record
    assert record["not_compared"] == [{"code": "relation_changed"}]


def test_the_locks_listed_for_a_backend_must_include_every_recorded_member(loader):
    build(loader, "CREATE TABLE types.t (id int, v text)")
    with connect("diff_reader") as holder, connect("diff_reader") as second:
        holder.execute("BEGIN")
        holder.execute("LOCK TABLE types.t IN ACCESS SHARE MODE")
        oid = holder.execute("SELECT 'types.t'::regclass::int8").fetchone()[0]
        recorded = [catalog.Relation(SCHEMA, "t", "r", [], oid, catalog.read_closure(second, oid))]
        pid = holder.execute("SELECT pg_backend_pid()").fetchone()[0]
        assert catalog.missing_locks(second, pid, recorded) == []
        assert catalog.missing_locks(second, 0, recorded) == [oid]
        holder.execute("ROLLBACK")
        assert catalog.missing_locks(second, pid, recorded) == [oid]
