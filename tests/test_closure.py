"""The read closure (docs/comparison-rules.md section 7, decision 0007): every relation a read depends on is found in the
snapshot (views through their rules, inheritance and partitions, materialized views as leaves), locked where it can be locked
(verified in pg_locks, not assumed), fingerprinted, and checked again from the committed catalog when the run is over. What the
engine cannot see through (a user-defined function, a volatile function, a relation kind it does not read) makes the run
incomplete. Where a real lock cannot hold the window between the snapshot and the first data statement, a test hook runs DDL
there; where a lock can hold it, the test proves the DDL waits."""

import threading
import time

import psycopg
import pytest

from conftest import connect
from table_diff import catalog, compare
from test_consistency import Engine, holder  # noqa: F401  (Engine is used by the lock tests)

SCHEMA = "closure"
GRANTS = ("GRANT USAGE ON SCHEMA closure TO diff_reader", "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA closure TO diff_reader")


@pytest.fixture
def loader():
    with connect("fixture_loader") as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        connection.execute(f"CREATE SCHEMA {SCHEMA}")
        yield connection
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def sql_all(loader, *statements):
    for statement in statements:
        loader.execute(statement)
    for grant in GRANTS:
        loader.execute(grant)


def ddl(*statements):
    """DDL committed by another session in one transaction (a hook runs this inside the engine's run)."""
    with connect("fixture_loader") as other:
        other.execute("BEGIN")
        for statement in statements:
            other.execute(statement)
        other.execute("COMMIT")


def run(before, after, hooks=None, **options):
    with connect("diff_reader") as reader:
        return compare.compare(reader, (SCHEMA, before), (SCHEMA, after), ["id"], _hooks=hooks, **options)


def changed(record):
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record
    assert record["not_compared"] == [{"code": "relation_changed"}] and record["rows"] is None and record["examples"] is None


# --- N1: partitions and inheritance children attached after the snapshot ------------------------------------------------------

def test_a_partition_attached_after_the_snapshot_is_detected_not_read_as_a_mixed_state(loader):
    sql_all(loader,
            "CREATE TABLE closure.p (id int, v text) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p1 PARTITION OF closure.p FOR VALUES FROM (0) TO (3)",
            "INSERT INTO closure.p VALUES (1, 'a'), (2, 'b')",
            "CREATE TABLE closure.p2 (id int, v text)", "INSERT INTO closure.p2 VALUES (3, 'c')",
            "CREATE TABLE closure.pref (id int, v text)", "INSERT INTO closure.pref VALUES (1, 'a'), (2, 'b'), (3, 'c')")
    hook = lambda: ddl("UPDATE closure.p SET v = 'z' WHERE id = 1", "ALTER TABLE closure.p ATTACH PARTITION closure.p2 FOR VALUES FROM (3) TO (6)")  # noqa: E731
    changed(run("p", "pref", {"after_catalog": hook}))


def test_an_inheritance_child_added_after_the_snapshot_is_detected(loader):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "INSERT INTO closure.t VALUES (1, 'a'), (2, 'b')",
            "CREATE TABLE closure.c (id int, v text)", "INSERT INTO closure.c VALUES (3, 'c')",
            "CREATE TABLE closure.ref (id int, v text)", "INSERT INTO closure.ref VALUES (1, 'a'), (2, 'b'), (3, 'c')")
    hook = lambda: ddl("UPDATE closure.t SET v = 'z' WHERE id = 1", "ALTER TABLE closure.c INHERIT closure.t")  # noqa: E731
    changed(run("t", "ref", {"after_catalog": hook}))


def test_a_partition_of_a_partition_attached_after_the_snapshot_is_detected(loader):
    sql_all(loader,
            "CREATE TABLE closure.p (id int, v text) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p1 PARTITION OF closure.p FOR VALUES FROM (0) TO (10) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p11 PARTITION OF closure.p1 FOR VALUES FROM (0) TO (5)",
            "INSERT INTO closure.p VALUES (1, 'a')",
            "CREATE TABLE closure.p12 (id int, v text)", "INSERT INTO closure.p12 VALUES (6, 'x')",
            "CREATE TABLE closure.ref (id int, v text)", "INSERT INTO closure.ref VALUES (1, 'a'), (6, 'x')")
    changed(run("p", "ref", {"after_catalog": lambda: ddl("ALTER TABLE closure.p1 ATTACH PARTITION closure.p12 FOR VALUES FROM (5) TO (10)")}))


def test_a_view_over_a_partitioned_table_sees_a_partition_attached_after_the_snapshot(loader):
    sql_all(loader,
            "CREATE TABLE closure.p (id int, v text) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p1 PARTITION OF closure.p FOR VALUES FROM (0) TO (3)",
            "INSERT INTO closure.p VALUES (1, 'a'), (2, 'b')",
            "CREATE TABLE closure.p2 (id int, v text)", "INSERT INTO closure.p2 VALUES (3, 'c')",
            "CREATE VIEW closure.vp AS SELECT * FROM closure.p",
            "CREATE TABLE closure.ref (id int, v text)", "INSERT INTO closure.ref VALUES (1, 'a'), (2, 'b'), (3, 'c')")
    changed(run("vp", "ref", {"after_catalog": lambda: ddl("ALTER TABLE closure.p ATTACH PARTITION closure.p2 FOR VALUES FROM (3) TO (6)")}))


# --- DDL that needs a lock the engine holds waits for the engine ----------------------------------------------------------------------

def waits_for_the_engine(loader, statement):
    """Run `statement` in a session of its own from the moment the engine holds its locks; the hook returns only once that
    session is seen waiting for a lock (or after a generous bound, which fails the test). The engine then ends and the
    statement goes through: nothing about its result is asserted here, only that it could not run in between."""
    seen = {}
    other = psycopg.connect(user="fixture_loader", autocommit=True, application_name="tdv-ddl")

    def go():
        try:
            other.execute(statement)
        except psycopg.Error as error:
            seen["error"] = error

    worker = threading.Thread(target=go, daemon=True)

    def hook():
        worker.start()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            row = loader.execute("SELECT wait_event_type FROM pg_stat_activity WHERE application_name = 'tdv-ddl'").fetchone()
            if row is not None and row[0] == "Lock":
                seen["blocked"] = True
                return
            time.sleep(0.05)
        seen["blocked"] = False

    return seen, hook, worker, other


@pytest.mark.parametrize("statement", [
    "ALTER TABLE closure.p DETACH PARTITION closure.p1",
    "ALTER TABLE closure.c NO INHERIT closure.t",
    "ALTER VIEW closure.v RENAME TO v_old",
    "CREATE OR REPLACE VIEW closure.v AS SELECT id, 'other'::text AS v FROM closure.t",
    "ALTER TABLE closure.t RENAME TO t_old",
    "TRUNCATE closure.c",
    "ALTER TABLE closure.t ALTER COLUMN v TYPE varchar(5)",
])
def test_ddl_that_could_change_what_the_engine_reads_waits_until_the_engine_is_done(loader, statement):
    sql_all(loader,
            "CREATE TABLE closure.p (id int, v text) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p1 PARTITION OF closure.p FOR VALUES FROM (0) TO (3)",
            "CREATE TABLE closure.t (id int, v text)", "CREATE TABLE closure.c () INHERITS (closure.t)",
            "INSERT INTO closure.t VALUES (1, 'a')", "INSERT INTO closure.c VALUES (2, 'b')",
            "CREATE VIEW closure.v AS SELECT * FROM closure.t",
            "CREATE VIEW closure.vp AS SELECT * FROM closure.p",
            "CREATE VIEW closure.vv AS SELECT v.id, v.v FROM closure.v v JOIN closure.vp ON vp.id = v.id")
    seen, hook, worker, other = waits_for_the_engine(loader, statement)
    try:
        run("vv", "t", {"after_lock": hook})
    finally:
        worker.join(30)
        other.close()
    assert seen.get("blocked") is True, seen


# --- N2: a materialized view cannot be locked by LOCK; the engine locks it by name and proves which relation it locked -------------

def test_a_materialized_view_renamed_away_and_another_relation_renamed_into_its_name_is_detected(loader):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "INSERT INTO closure.t VALUES (1, 'a'), (2, 'b')",
            "CREATE MATERIALIZED VIEW closure.m AS SELECT * FROM closure.t",
            "CREATE TABLE closure.x (id int, v text)", "INSERT INTO closure.x VALUES (1, 'Z'), (2, 'Y'), (3, 'X')",
            "CREATE TABLE closure.ref (id int, v text)", "INSERT INTO closure.ref VALUES (1, 'Z'), (2, 'Y'), (3, 'X')")
    hook = lambda: ddl("ALTER MATERIALIZED VIEW closure.m RENAME TO m_old", "ALTER TABLE closure.x RENAME TO m")  # noqa: E731
    changed(run("m", "ref", {"after_catalog": hook}))


def test_a_view_over_a_materialized_view_that_is_swapped_the_same_way_is_detected(loader):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "INSERT INTO closure.t VALUES (1, 'a')",
            "CREATE MATERIALIZED VIEW closure.m AS SELECT * FROM closure.t",
            "CREATE VIEW closure.vm AS SELECT * FROM closure.m",
            "CREATE TABLE closure.x (id int, v text)", "INSERT INTO closure.x VALUES (1, 'Z')",
            "CREATE TABLE closure.ref (id int, v text)", "INSERT INTO closure.ref VALUES (1, 'Z')")
    hook = lambda: ddl("ALTER MATERIALIZED VIEW closure.m RENAME TO m_old", "ALTER TABLE closure.x RENAME TO m")  # noqa: E731
    changed(run("vm", "ref", {"after_catalog": hook}))


# --- opaque dependencies make the run incomplete ----------------------------------------------------------------------------------------

def opaque(side, kind):
    return {"code": "opaque_dependency", "side": side, "class": kind}


def test_views_over_functions_that_read_tables_are_incomplete_and_never_identical_after_a_truncate(loader):
    sql_all(loader,
            "CREATE TABLE closure.fb (id int, v text)", "INSERT INTO closure.fb VALUES (1, 'a'), (2, 'b')",
            "CREATE TABLE closure.fa (id int, v text)", "INSERT INTO closure.fa VALUES (1, 'CHANGED'), (3, 'new')",
            "CREATE FUNCTION closure.readb() RETURNS SETOF closure.fb LANGUAGE sql STABLE AS 'SELECT * FROM closure.fb'",
            "CREATE FUNCTION closure.reada() RETURNS SETOF closure.fa LANGUAGE sql STABLE AS 'SELECT * FROM closure.fa'",
            "CREATE VIEW closure.vfb AS SELECT * FROM closure.readb()", "CREATE VIEW closure.vfa AS SELECT * FROM closure.reada()")
    record = run("vfb", "vfa", {"after_catalog": lambda: ddl("TRUNCATE closure.fb, closure.fa")})
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False)
    assert {item["class"] for item in record["not_compared"] if item["side"] == "before"} >= {"function"}
    assert {item["class"] for item in record["not_compared"] if item["side"] == "after"} >= {"function"}
    assert record["rows"] is None and record["examples"] is None and record["schema"] is not None


def test_a_volatile_builtin_in_a_view_is_opaque_and_a_view_with_ordinary_builtins_is_not(loader):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "INSERT INTO closure.t VALUES (1, 'A'), (2, 'b')",
            "CREATE TABLE closure.same (id int, v text)", "INSERT INTO closure.same VALUES (1, 'a'), (2, 'b')",
            "CREATE VIEW closure.vr AS SELECT id, lower(v) AS v, random() AS r FROM closure.t",
            "CREATE VIEW closure.vn AS SELECT t.id, lower(coalesce(t.v, '')) AS v, count(*) OVER () AS n, now()::date AS d, t.id::text AS s "
            "FROM closure.t t JOIN closure.same s ON s.id = t.id")
    record = run("vr", "same")
    assert (record["outcome"], record["complete"], record["rows"]) == ("different", False, None)      # the extra column r is a schema difference
    assert record["not_compared"] == [opaque("before", "volatile_function")]
    ordinary = run("vn", "same")
    assert ordinary["not_compared"] == [] and ordinary["complete"] is True and ordinary["outcome"] == "different"   # n, d and s exist on one side only


def test_ordinary_relations_stay_complete(loader):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "INSERT INTO closure.t VALUES (1, 'a'), (2, 'b')",
            "CREATE TABLE closure.same (id int, v text)", "INSERT INTO closure.same VALUES (1, 'a'), (2, 'b')",
            "CREATE TABLE closure.p (id int, v text) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p1 PARTITION OF closure.p FOR VALUES FROM (0) TO (10) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p11 PARTITION OF closure.p1 FOR VALUES FROM (0) TO (5)",
            "INSERT INTO closure.p SELECT * FROM closure.t",
            "CREATE TABLE closure.child () INHERITS (closure.same)",
            "CREATE MATERIALIZED VIEW closure.m AS SELECT * FROM closure.t",
            "CREATE VIEW closure.v1 AS SELECT id, v FROM closure.t WHERE id > 0",
            "CREATE VIEW closure.v2 AS SELECT id, upper(v) AS v FROM closure.v1 UNION ALL SELECT id, upper(v) FROM closure.child",
            "CREATE VIEW closure.vp AS SELECT * FROM closure.p", "CREATE VIEW closure.vm AS SELECT * FROM closure.m",
            "CREATE VIEW closure.vg AS SELECT id, max(v) AS v FROM closure.t GROUP BY id")
    for before in ("t", "p", "m", "v1", "vp", "vm", "vg"):
        record = run(before, "same")
        assert (record["outcome"], record["exit"], record["complete"], record["not_compared"]) == ("identical", 0, True, []), before
    assert run("v2", "same")["complete"] is True


# --- the locks are checked, not assumed --------------------------------------------------------------------------------------------------

def test_every_member_of_the_closure_is_locked_when_the_data_statements_start(loader):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "CREATE TABLE closure.c () INHERITS (closure.t)",
            "CREATE TABLE closure.p (id int, v text) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p1 PARTITION OF closure.p FOR VALUES FROM (0) TO (10) PARTITION BY RANGE (id)",
            "CREATE TABLE closure.p11 PARTITION OF closure.p1 FOR VALUES FROM (0) TO (5)",
            "CREATE MATERIALIZED VIEW closure.m AS SELECT * FROM closure.t",
            "CREATE VIEW closure.v1 AS SELECT t.id, p.v FROM closure.t JOIN closure.p ON p.id = t.id",
            "CREATE VIEW closure.v2 AS SELECT * FROM closure.v1 UNION ALL SELECT id, v FROM closure.m",
            "CREATE VIEW closure.v3 AS SELECT * FROM closure.v2")
    seen = {}
    with connect("diff_reader") as reader:
        def look():
            oid = reader.execute("SELECT 'closure.v3'::regclass::int8").fetchone()[0]
            members = catalog.read_closure(reader, oid).members
            held = {row[0] for row in reader.execute(
                "SELECT relation::int8 FROM pg_locks WHERE locktype = 'relation' AND pid = pg_backend_pid() AND mode = 'AccessShareLock'")}
            seen["members"] = sorted(m.name for m in members)
            seen["unlocked"] = sorted(m.name for m in members if m.oid not in held)
        compare.compare(reader, (SCHEMA, "v3"), (SCHEMA, "v3"), ["id"], _hooks={"after_lock": look})
    assert seen["members"] == ["c", "m", "p", "p1", "p11", "t", "v1", "v2", "v3"] and seen["unlocked"] == []


# --- the fingerprint and the validation --------------------------------------------------------------------------------------------------

def closure_of(name):
    with connect("diff_reader") as reader:
        oid = reader.execute("SELECT %s::regclass::int8", [f"{SCHEMA}.{name}"]).fetchone()[0]
        return catalog.read_closure(reader, oid)


@pytest.mark.parametrize("statements", [
    ["CREATE OR REPLACE VIEW closure.v AS SELECT id, 'other'::text AS v FROM closure.t"],
    ["ALTER TABLE closure.t RENAME TO t_new"],
    ["TRUNCATE closure.t"],
    ["ALTER TABLE closure.c INHERIT closure.t"],
    ["DROP VIEW closure.v", "CREATE VIEW closure.v AS SELECT * FROM closure.t"],
], ids=["view-redefined", "member-renamed", "member-truncated", "child-added", "view-recreated"])
def test_the_fingerprint_of_the_closure_changes_with_each_kind_of_change(loader, statements):
    sql_all(loader,
            "CREATE TABLE closure.t (id int, v text)", "CREATE TABLE closure.c (id int, v text)",
            "CREATE VIEW closure.v AS SELECT * FROM closure.t")
    before = closure_of("v")
    assert closure_of("v") == before                      # stable when nothing changed
    ddl(*statements)
    with connect("diff_reader") as reader:
        found = reader.execute("SELECT to_regclass(%s)", [f"{SCHEMA}.v"]).fetchone()[0]
    assert found is not None and closure_of("v") != before


def test_validation_compares_the_names_again_and_the_whole_closure(loader):
    sql_all(loader, "CREATE TABLE closure.t (id int, v text)", "CREATE VIEW closure.v AS SELECT * FROM closure.t")
    with connect("diff_reader") as reader:
        relation = catalog.read_relation(reader, SCHEMA, "v")
        relation.closure = catalog.read_closure(reader, relation.oid)
        assert catalog.unchanged(reader, [relation]) is True
        ddl("ALTER VIEW closure.v RENAME TO v_old", "ALTER TABLE closure.t RENAME TO v")
        assert catalog.unchanged(reader, [relation]) is False


# --- row-level security is told from a privilege by the catalog, not by the language of the message --------------------------------

def test_row_security_is_recognised_from_the_catalog(loader):
    sql_all(loader, "CREATE TABLE closure.plain (id int)", "CREATE TABLE closure.guarded (id int)",
            "ALTER TABLE closure.guarded ENABLE ROW LEVEL SECURITY")
    with connect("diff_reader") as reader:
        oids = {name: reader.execute("SELECT %s::regclass::int8", [f"{SCHEMA}.{name}"]).fetchone()[0] for name in ("plain", "guarded")}
        assert catalog.has_row_security(reader, [oids["plain"]]) is False
        assert catalog.has_row_security(reader, [oids["guarded"]]) is True
        assert catalog.has_row_security(reader, [oids["plain"], oids["guarded"]]) is True
        assert catalog.has_row_security(reader, []) is False
