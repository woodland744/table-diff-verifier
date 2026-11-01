"""Round 4 (decision 0007, "lists of known-good things"): a view is read only when everything it calls is known to be
transparent, and what the engine read is validated while its locks are still held.

A. Every function a closure member's rule reaches is opaque unless it is immutable and in pg_catalog, or on a short audited
   list of stable functions fixed for the transaction under the settings the engine pins. Every relation is opaque unless it
   is a plain table, partitioned table, view or materialized view outside the system schemas.
B. The validation runs inside the transaction, before the locks are released, so a change that is queued behind the engine
   cannot commit and restore the recorded state before it is looked at."""

import threading
import time

import psycopg
import pytest

from conftest import connect
from table_diff import catalog, compare
from table_diff.errors import EngineError
from test_closure import ddl, waits_for_the_engine
from test_consistency import Engine  # noqa: F401

SCHEMA = "trust"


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


def classes(record, side="before"):
    return sorted(item["class"] for item in record["not_compared"] if item["code"] == "opaque_dependency" and item["side"] == side)


BASE = ("CREATE TABLE trust.cb (id int, v text)", "INSERT INTO trust.cb VALUES (1, 'a'), (2, 'b'), (3, 'c')",
        "CREATE TABLE trust.cref (id int, v text)", "INSERT INTO trust.cref VALUES (1, 'a'), (2, 'b')")


# --- A: the known-good lists -------------------------------------------------------------------------------------------------------------

OPAQUE_VIEWS = {
    "to_regclass": ("SELECT * FROM trust.cb WHERE id < 3 OR pg_catalog.to_regclass('trust.marker') IS NULL", ["reg_type", "stable_function"]),
    "has_table_privilege": ("SELECT * FROM trust.cb WHERE id < 3 OR pg_catalog.has_table_privilege('diff_reader', 'trust.flag', 'SELECT')", ["stable_function"]),
    "current_setting": ("SELECT id, v || pg_catalog.current_setting('TimeZone') AS v FROM trust.cb", ["stable_function"]),
    "concat": ("SELECT id, pg_catalog.concat(v, 'x') AS v FROM trust.cb", ["stable_function"]),
    "statement_timestamp": ("SELECT id, v FROM trust.cb WHERE pg_catalog.statement_timestamp() > '2000-01-01'::timestamptz", ["stable_function"]),
    "random": ("SELECT id, v FROM trust.cb WHERE random() < 2", ["volatile_function"]),
    "pg_stat view": ("SELECT relid::int AS id, relname::text AS v FROM pg_catalog.pg_stat_user_tables", ["stable_function", "system_relation", "type"]),
    "pg_class": ("SELECT oid::int AS id, relname::text AS v FROM pg_catalog.pg_class", ["system_relation"]),
    "information_schema": ("SELECT ordinal_position::int AS id, column_name::text AS v FROM information_schema.columns", ["function", "reg_type", "stable_function", "system_relation", "type"]),
    "tablesample": ("SELECT id, v FROM trust.cb TABLESAMPLE SYSTEM (100)", ["unparsed_rule"]),
    "range frame": ("SELECT id, v, sum(id) OVER (ORDER BY id RANGE BETWEEN 1 PRECEDING AND CURRENT ROW) AS s FROM trust.cb", ["unparsed_rule"]),
    "cast to regclass": ("SELECT id, v::pg_catalog.regclass::text AS v FROM trust.cb", ["reg_type", "stable_function"]),
    "cast to a user type": ("SELECT id, v::trust.te::text AS v FROM trust.cb", ["type"]),
}


@pytest.mark.parametrize("name", sorted(OPAQUE_VIEWS))
def test_a_view_that_reaches_anything_not_known_to_be_transparent_is_incomplete(loader, name):
    view, expected = OPAQUE_VIEWS[name]
    build(loader, "CREATE TYPE trust.te AS ENUM ('a', 'b', 'c')", *BASE, f"CREATE VIEW trust.cv AS {view}")
    record = run("cv", "cref")
    assert record["complete"] is False and record["rows"] is None
    assert classes(record) == sorted(expected), (name, classes(record))
    assert classes(record, "after") == []


def test_the_reviewers_live_catalog_input_is_incomplete_not_identical(loader):
    """cv reads the live catalog through to_regclass: after a concurrent CREATE TABLE and UPDATE it would be identical."""
    build(loader, *BASE, "CREATE VIEW trust.cv AS SELECT * FROM trust.cb WHERE id < 3 OR pg_catalog.to_regclass('trust.marker') IS NULL")
    hook = lambda: ddl("CREATE TABLE trust.marker (x int)", "UPDATE trust.cb SET v = 'z' WHERE id = 1")  # noqa: E731
    record = run("cv", "cref", {"after_lock": hook})
    assert record["complete"] is False and record["rows"] is None and "stable_function" in classes(record)


ORDINARY_VIEWS = {
    "text functions": "SELECT id, lower(upper(coalesce(v, ''))) AS v FROM trust.cb",
    "casts": "SELECT id::bigint::numeric::int AS id, v::text AS v FROM trust.cb",
    "aggregate": "SELECT id, max(v) AS v FROM trust.cb GROUP BY id",
    "window": "SELECT id, v, count(*) OVER () AS n, row_number() OVER (ORDER BY id) AS r FROM trust.cb",
    "join": "SELECT a.id, b.v FROM trust.cb a JOIN trust.cref b ON a.id = b.id",
    "string_agg and array_agg": "SELECT id, string_agg(v, ',') AS v, (array_agg(v))[1] AS w FROM trust.cb GROUP BY id",
    "now and the date family": "SELECT id, v, now() AS a, now()::date AS b, date_trunc('day', now()) AS c, extract(year from now()) AS d, current_date AS e FROM trust.cb",
    "timestamp text round trip": "SELECT id, ('2026-01-02 03:04:05+00'::timestamptz)::text AS v, v::text::text AS w, ('2026-01-02'::text)::timestamptz AS t FROM trust.cb",
    "operators": "SELECT id, v || 'x' AS v, id + 1 AS n FROM trust.cb WHERE v LIKE '%' AND id BETWEEN 0 AND 9 AND v IS NOT NULL",
    "row comparison": "SELECT id, v FROM trust.cb WHERE (id, v) < (9, 'z') ORDER BY id",
    "view over view": "SELECT id, v FROM trust.vbase",
    "generate_series": "SELECT g AS id, 'x' AS v FROM generate_series(1, 3) g",
}


@pytest.mark.parametrize("name", sorted(ORDINARY_VIEWS))
def test_ordinary_views_with_builtins_stay_complete(loader, name):
    build(loader, *BASE, "CREATE VIEW trust.vbase AS SELECT id, v FROM trust.cb", f"CREATE VIEW trust.cv AS {ORDINARY_VIEWS[name]}")
    record = run("cv", "cref")
    assert record["not_compared"] == [] and record["complete"] is True and record["rows"] is not None, (name, record["not_compared"])


def test_a_table_with_an_index_and_large_values_is_complete_the_locks_on_indexes_and_toast_are_not_foreign(loader):
    build(loader, "CREATE TABLE trust.big (id int PRIMARY KEY, v text)", "CREATE TABLE trust.bigref (id int PRIMARY KEY, v text)")
    for table in ("big", "bigref"):
        loader.execute(f"INSERT INTO trust.{table} SELECT g, repeat(md5(g::text), 400) FROM generate_series(1, 200) g")
    record = run("big", "bigref")
    assert (record["outcome"], record["complete"], record["rows"]["paired"]) == ("identical", True, 200)


def test_the_non_immutable_functions_the_tool_trusts_exist_with_the_volatility_the_audit_recorded():
    with connect("diff_reader") as reader:
        for identity, volatility in catalog.TRUSTED_NON_IMMUTABLE.items():
            rows = reader.execute("SELECT p.provolatile::text FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'pg_catalog'::regnamespace "
                                  "AND p.proname || '(' || pg_catalog.pg_get_function_identity_arguments(p.oid) || ')' = %s", [identity]).fetchall()
            assert rows == [(volatility,)], (identity, rows)
        assert len(catalog.TRUSTED_NON_IMMUTABLE) == 10 and set(catalog.TRUSTED_NON_IMMUTABLE.values()) == {"s"}


def test_the_rule_text_the_scan_reads_has_the_shape_the_scan_assumes(loader):
    """Fail closed: the function and operator oids are read from the stored rule text, so the count of each node kind must equal the
    count of the field read from it, here for a view that holds all of them."""
    build(loader, *BASE, "CREATE VIEW trust.rich AS SELECT a.id, lower(a.v) AS v, max(a.id) AS mx, count(*) OVER (PARTITION BY a.id) AS n, "
                         "sum(a.id) OVER () AS s, a.id IS DISTINCT FROM 1 AS d, nullif(a.v, 'x') AS q, a.id = ANY (ARRAY[1, 2]) AS r "
                         "FROM trust.cb a WHERE a.id + 1 > 0 GROUP BY a.id, a.v")
    with connect("diff_reader") as reader:
        oid = reader.execute("SELECT 'trust.rich'::regclass::int8").fetchone()[0]
        shapes = reader.execute(catalog.RULE_SHAPES, [oid]).fetchall()
        assert catalog.read_closure(reader, oid).opaque == ()
    assert shapes and all(nodes == fields for _, nodes, fields in shapes) and {kind for kind, _, _ in shapes} == {"funcid", "opfuncid", "aggfnoid", "winfnoid"}
    assert all(nodes > 0 for _, nodes, _ in shapes)


def test_a_materialized_view_the_role_cannot_select_is_not_lockable_and_the_run_is_incomplete_not_an_error(loader):
    build(loader, *BASE, "CREATE MATERIALIZED VIEW trust.m AS SELECT * FROM trust.cb", "CREATE VIEW trust.vm AS SELECT * FROM trust.m",
          "REVOKE SELECT ON trust.m FROM diff_reader")
    record = run("vm", "cref")
    assert (record["outcome"], record["complete"], record["rows"]) == ("incomplete", False, None)
    assert [item for item in record["not_compared"] if item["code"] == "opaque_dependency"] == [{"code": "opaque_dependency", "side": "before", "class": "not_lockable"}]


def test_the_fingerprint_includes_the_columns_so_a_rename_swap_on_a_materialized_view_changes_it(loader):
    build(loader, "CREATE TABLE trust.t (id int, a text, b text)", "CREATE MATERIALIZED VIEW trust.m AS SELECT * FROM trust.t")

    def closure():
        with connect("diff_reader") as reader:
            return catalog.read_closure(reader, reader.execute("SELECT 'trust.m'::regclass::int8").fetchone()[0])
    before = closure()
    ddl("ALTER MATERIALIZED VIEW trust.m RENAME COLUMN a TO tmp", "ALTER MATERIALIZED VIEW trust.m RENAME COLUMN b TO a", "ALTER MATERIALIZED VIEW trust.m RENAME COLUMN tmp TO b")
    assert closure() != before


# --- B: validation under the locks ----------------------------------------------------------------------------------------------------

def partitioned(loader):
    build(loader,
          "CREATE TABLE trust.p (id int, v text) PARTITION BY RANGE (id)",
          "CREATE TABLE trust.p1 PARTITION OF trust.p FOR VALUES FROM (0) TO (3)", "INSERT INTO trust.p VALUES (1, 'a'), (2, 'b')",
          "CREATE TABLE trust.p2 (id int, v text)", "INSERT INTO trust.p2 VALUES (3, 'c')",
          "CREATE TABLE trust.pref (id int, v text)", "INSERT INTO trust.pref VALUES (1, 'a'), (2, 'b'), (3, 'c')")


def inherited(loader):
    build(loader,
          "CREATE TABLE trust.t (id int, v text)", "INSERT INTO trust.t VALUES (1, 'a'), (2, 'b')",
          "CREATE TABLE trust.c (id int, v text)", "INSERT INTO trust.c VALUES (3, 'c')",
          "CREATE TABLE trust.tref (id int, v text)", "INSERT INTO trust.tref VALUES (1, 'a'), (2, 'b'), (3, 'c')")


def changed(record):
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record
    assert record["not_compared"] == [{"code": "relation_changed"}] and record["rows"] is None and record["examples"] is None


def test_an_attach_in_the_window_and_a_detach_queued_behind_the_engine_cannot_restore_the_recorded_state(loader):
    partitioned(loader)
    seen, queue, worker, other = waits_for_the_engine(loader, "ALTER TABLE trust.p DETACH PARTITION trust.p2")
    attach = lambda: ddl("UPDATE trust.p SET v = 'z' WHERE id = 1", "ALTER TABLE trust.p ATTACH PARTITION trust.p2 FOR VALUES FROM (3) TO (6)")  # noqa: E731
    try:
        record = run("p", "pref", {"after_lock": attach, "before_validation": queue})
    finally:
        worker.join(30)
        other.close()
    assert seen.get("blocked") is True, seen
    changed(record)


def test_an_inherit_in_the_window_and_a_no_inherit_queued_behind_the_engine_cannot_restore_the_recorded_state(loader):
    inherited(loader)
    seen, queue, worker, other = waits_for_the_engine(loader, "ALTER TABLE trust.c NO INHERIT trust.t")
    inherit = lambda: ddl("UPDATE trust.t SET v = 'z' WHERE id = 1", "ALTER TABLE trust.c INHERIT trust.t")  # noqa: E731
    try:
        record = run("t", "tref", {"after_lock": inherit, "before_validation": queue})
    finally:
        worker.join(30)
        other.close()
    assert seen.get("blocked") is True, seen
    changed(record)


def test_the_unforced_race_never_reports_identical_and_complete_for_relations_that_differ_in_every_committed_state(loader, capsys):
    """A session attaches p2 (with an UPDATE that keeps every committed state different from pref) and detaches it again, over and
    over, while the engine runs: whatever the scheduler does, the result is a detected change or a difference, never identical."""
    partitioned(loader)
    stop = threading.Event()
    attempts = {"cycles": 0}

    def churn():
        with psycopg.connect(user="fixture_loader", autocommit=True) as session:
            while not stop.is_set():
                try:
                    session.execute("BEGIN")
                    session.execute("UPDATE trust.p SET v = 'z' WHERE id = 1")
                    session.execute("ALTER TABLE trust.p ATTACH PARTITION trust.p2 FOR VALUES FROM (3) TO (6)")
                    session.execute("COMMIT")
                    session.execute("ALTER TABLE trust.p DETACH PARTITION trust.p2")
                    attempts["cycles"] += 1
                except psycopg.Error:
                    session.execute("ROLLBACK")

    worker = threading.Thread(target=churn, daemon=True)
    worker.start()
    histogram = {}
    try:
        for _ in range(30):
            record = run("p", "pref", timeout=60)
            key = (record["outcome"], record["complete"], tuple(item["code"] for item in record["not_compared"]))
            histogram[key] = histogram.get(key, 0) + 1
            assert record["outcome"] != "identical", record
    finally:
        stop.set()
        worker.join(30)
    with capsys.disabled():
        print(f"\nrace outcomes over 30 runs and {attempts['cycles']} attach/detach cycles: {sorted(histogram.items())}")
    assert attempts["cycles"] > 0


def attach_between_the_totals_and_the_counts(monkeypatch, *, damage=False):
    """ATTACH PARTITION is not MVCC-safe: a query of the parent inside an open snapshot sees the new partition's rows. Forced
    between the totals statements and the counts statement: the totals say 2 rows, the counts see 3. With `damage` nothing is
    attached and a total is made wrong instead: a mismatch that no change of the relations explains."""
    real = compare.read_counts

    def attach_then_read(session, plan, totals_before, totals_after):
        assert totals_before[0] == 2, totals_before
        if damage:
            totals_before = (totals_before[0] + 1, *totals_before[1:])
        else:
            with connect("fixture_loader") as other:
                other.execute("ALTER TABLE trust.p ATTACH PARTITION trust.p2 FOR VALUES FROM (3) TO (6)")
        return real(session, plan, totals_before, totals_after)

    monkeypatch.setattr(compare, "read_counts", attach_then_read)


def test_a_partition_attached_between_the_totals_and_the_counts_is_relation_changed_exit_2(loader, monkeypatch):
    """The structural guard fires (the counts do not add up to the totals) and the validation under the locks explains it: the
    run is incomplete with `relation_changed`, as section 4 and section 7 row 3 promise, never exit 3 and never identical."""
    partitioned(loader)
    attach_between_the_totals_and_the_counts(monkeypatch)
    record = run("p", "pref")
    assert (record["outcome"], record["exit"], record["complete"]) == ("incomplete", 2, False), record
    assert [item["code"] for item in record["not_compared"]] == ["relation_changed"], record
    assert record["rows"] is None and record["examples"] is None, record


def test_a_mismatch_that_no_change_of_the_relations_explains_is_still_an_engine_error_exit_3(loader, monkeypatch):
    """The guard is also the check on the engine's own counting: when the validation finds nothing changed, the mismatch is a
    fault of the engine and stays an error (exit 3), not a verdict."""
    partitioned(loader)
    attach_between_the_totals_and_the_counts(monkeypatch, damage=True)
    with pytest.raises(EngineError) as raised:
        run("p", "pref")
    assert (raised.value.role, raised.value.code, raised.value.exit_code) == ("engine", "partition_mismatch", 3)


def test_the_locks_of_a_backend_are_reported_when_no_recorded_closure_holds_them_and_indexes_toast_and_catalogs_are_not(loader):
    """The exclusion must not be too wide: a data table is reported, its index, its toast table and the catalogs the queries
    touched are not, and a relation that is recorded is not."""
    build(loader, "CREATE TABLE trust.x (id int PRIMARY KEY, v text)", "INSERT INTO trust.x SELECT g, (SELECT string_agg(md5(random()::text || g::text || i::text), '') FROM generate_series(1, 400) i) FROM generate_series(1, 50) g",
          "CREATE TABLE trust.y (id int)")
    with connect("diff_reader") as holder_session, connect("diff_reader") as second:
        holder_session.execute("BEGIN")
        holder_session.execute("SELECT v FROM trust.x WHERE id = 7").fetchall()          # the primary key index and the catalogs
        pid = holder_session.info.backend_pid
        oid = lambda name: holder_session.execute("SELECT %s::regclass::int8", [f"trust.{name}"]).fetchone()[0]  # noqa: E731
        x, y = oid("x"), oid("y")
        held = {row[0] for row in holder_session.execute("SELECT relation::int8 FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'relation'")}
        kinds = {row[0] for row in second.execute("SELECT c.relkind::text FROM pg_class c WHERE c.oid::int8 = ANY(%s)", [list(held)])}
        assert {"r", "i"} <= kinds                                            # the probe really locked the table and its index (a toast lock is released at once)
        recorded_y = [catalog.Relation(SCHEMA, "y", "r", [], y, catalog.read_closure(second, y))]
        recorded_x = [catalog.Relation(SCHEMA, "x", "r", [], x, catalog.read_closure(second, x))]
        assert catalog.unrecorded_locks(second, pid, recorded_y) == [x]
        assert catalog.unrecorded_locks(second, pid, recorded_x) == []
        holder_session.execute("ROLLBACK")
