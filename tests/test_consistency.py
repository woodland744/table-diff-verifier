"""What `diff_reader` reads is not always what a relation holds (docs/comparison-rules.md section 7): concurrent DDL that is not
MVCC-safe, row-level security, a shadowed search_path, a relation that changes under the engine. Each way a read can be
narrowed or shifted is either prevented (a test shows the lock or the setting at work), detected (a test shows the incomplete
or error result) or a stated limit; no test here depends on timing, the interleaving is forced by a session that holds locks and
by polling `pg_stat_activity` until the engine is waiting."""

import threading
import time

import psycopg
import pytest
from psycopg import sql

from conftest import connect
from engine_helpers import assert_partitions
from table_diff import compare
from table_diff.errors import EngineError

SCHEMA = "consistency"


@pytest.fixture
def loader():
    with connect("fixture_loader") as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        connection.execute(f"CREATE SCHEMA {SCHEMA}")
        yield connection
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def pair(loader, before_rows, after_rows, columns="id int, v text"):
    loader.execute(f"CREATE TABLE {SCHEMA}.b ({columns})")
    loader.execute(f"CREATE TABLE {SCHEMA}.a ({columns})")
    for table, rows in (("b", before_rows), ("a", after_rows)):
        for row in rows:
            loader.execute(f"INSERT INTO {SCHEMA}.{table} VALUES %s" % ("(" + ", ".join(repr(x) if x is not None else "NULL" for x in row) + ")"))
    return (SCHEMA, "b"), (SCHEMA, "a")


class Engine(threading.Thread):
    """The engine in a session of its own, so that a test can hold locks on the other side of it."""

    count = 0

    def __init__(self, before, after, key=("id",), **options):
        super().__init__(daemon=True)
        Engine.count += 1
        self.name_in_activity = f"tdv-engine-{Engine.count}"
        self.args = (before, after, list(key))
        self.options = options
        self.result = self.error = None
        self.start()

    def run(self):
        try:
            with psycopg.connect(user="diff_reader", autocommit=True, application_name=self.name_in_activity) as connection:
                self.result = compare.compare(connection, *self.args, **self.options)
        except BaseException as error:  # noqa: BLE001 - reported to the test
            self.error = error

    def waiting_for_a_lock(self):
        with connect("diff_reader") as watcher:          # a role sees the activity of its own role only
            row = watcher.execute("SELECT wait_event_type FROM pg_stat_activity WHERE application_name = %s",
                                  [self.name_in_activity]).fetchone()
        return row is not None and row[0] == "Lock"

    def wait_until_blocked(self, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if not self.is_alive():
                raise AssertionError(f"the engine ended without waiting: {self.error!r} {self.result!r}")
            if self.waiting_for_a_lock():
                return
            time.sleep(0.05)
        raise AssertionError("the engine never waited for a lock")

    def finish(self, seconds=30):
        self.join(seconds)
        assert not self.is_alive()
        if self.error:
            raise self.error
        return self.result


def holder():
    return psycopg.connect(user="fixture_loader", autocommit=False)


# --- P1-1: non-MVCC-safe DDL cannot slip between the snapshot and the first lock ---------------------------------------------------

def test_a_truncate_and_reload_that_commits_while_the_engine_waits_is_seen_as_the_state_it_made(loader):
    before, after = pair(loader, [(1, "a"), (2, "b")], [(1, "CHANGED"), (3, "new")])
    with holder() as writer:
        writer.execute(f"TRUNCATE {SCHEMA}.b, {SCHEMA}.a")
        writer.execute(f"INSERT INTO {SCHEMA}.b VALUES (9, 'z')")
        writer.execute(f"INSERT INTO {SCHEMA}.a VALUES (9, 'z')")
        engine = Engine(before, after)
        engine.wait_until_blocked()
        writer.commit()
    record = engine.finish()
    assert (record["outcome"], record["complete"]) == ("identical", True), record
    assert (record["rows"]["before"], record["rows"]["after"], record["rows"]["paired"]) == (1, 1, 1)


def test_a_truncate_and_reload_that_rolls_back_leaves_the_engine_the_old_state_whole(loader):
    before, after = pair(loader, [(1, "a"), (2, "b")], [(1, "CHANGED"), (3, "new")])
    with holder() as writer:
        writer.execute(f"TRUNCATE {SCHEMA}.b, {SCHEMA}.a")
        engine = Engine(before, after)
        engine.wait_until_blocked()
        writer.rollback()
    record = engine.finish()
    assert (record["rows"]["before"], record["rows"]["after"], record["changed"], record["rows"]["only_before"], record["rows"]["only_after"]) == (2, 2, {"v": 1}, 1, 1)


def test_a_column_rename_that_commits_while_the_engine_waits_is_seen_whole_not_half_seen(loader):
    before, after = pair(loader, [(1, "x", "y")], [(1, "y", "x")], columns="id int, a text, b text")
    with holder() as writer:
        writer.execute(f"ALTER TABLE {SCHEMA}.a RENAME COLUMN b TO c")
        engine = Engine(before, after)
        engine.wait_until_blocked()
        writer.commit()
    record = engine.finish()
    assert record["schema"]["added"] == ["c"] and record["schema"]["removed"] == ["b"] and record["changed"] == {"a": 1}


def test_a_relation_dropped_and_recreated_while_the_engine_waits_is_the_new_relation_whole(loader):
    before, after = pair(loader, [(1, "a")], [(1, "a")])
    with holder() as writer:
        writer.execute(f"DROP TABLE {SCHEMA}.a")
        writer.execute(f"CREATE TABLE {SCHEMA}.a (id int, v text)")
        writer.execute(f"INSERT INTO {SCHEMA}.a VALUES (1, 'new')")
        engine = Engine(before, after)
        engine.wait_until_blocked()
        writer.commit()
    record = engine.finish()
    assert record["changed"] == {"v": 1} and record["rows"]["paired"] == 1


def test_a_lock_that_is_not_released_before_the_deadline_is_a_time_out_not_an_error_and_never_identical(loader):
    before, after = pair(loader, [(1, "a")], [(1, "a")])
    with holder() as writer:
        writer.execute(f"LOCK TABLE {SCHEMA}.a IN ACCESS EXCLUSIVE MODE")
        engine = Engine(before, after, timeout=1.5)
        started = time.monotonic()
        record = engine.finish()
        assert time.monotonic() - started < 10
    assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("incomplete", 2, False, True)
    assert {"code": "timed_out"} in record["not_compared"] and record["rows"] is None and record["schema"] is None


def test_a_view_is_protected_through_its_base_tables(loader):
    before, after = pair(loader, [(1, "a"), (2, "b")], [(1, "a")])
    loader.execute(f"CREATE VIEW {SCHEMA}.vb AS SELECT * FROM {SCHEMA}.b")
    with holder() as writer:
        writer.execute(f"TRUNCATE {SCHEMA}.b")
        writer.execute(f"INSERT INTO {SCHEMA}.b VALUES (1, 'a')")
        engine = Engine((SCHEMA, "vb"), after)
        engine.wait_until_blocked()
        writer.commit()
    record = engine.finish()
    assert (record["rows"]["before"], record["outcome"]) == (1, "identical")


def test_a_partitioned_table_and_an_inheritance_parent_are_locked_with_their_children(loader):
    loader.execute(f"CREATE TABLE {SCHEMA}.p (id int, v text) PARTITION BY RANGE (id)")
    loader.execute(f"CREATE TABLE {SCHEMA}.p1 PARTITION OF {SCHEMA}.p FOR VALUES FROM (0) TO (100)")
    loader.execute(f"CREATE TABLE {SCHEMA}.t (id int, v text)")
    loader.execute(f"CREATE TABLE {SCHEMA}.child () INHERITS ({SCHEMA}.t)")
    for relation in ("p1", "child"):
        loader.execute(f"INSERT INTO {SCHEMA}.{relation} VALUES (1, 'a')")
    for parent, child in (("p", "p1"), ("t", "child")):
        with holder() as writer:
            writer.execute(f"TRUNCATE {SCHEMA}.{child}")
            writer.execute(f"INSERT INTO {SCHEMA}.{child} VALUES (2, 'b')")
            engine = Engine((SCHEMA, parent), (SCHEMA, parent))
            engine.wait_until_blocked()
            writer.commit()
        record = engine.finish()
        assert record["rows"]["before"] == record["rows"]["after"] == 1 and record["outcome"] == "identical", parent
        loader.execute(f"DELETE FROM {SCHEMA}.{child}")
        loader.execute(f"INSERT INTO {SCHEMA}.{child} VALUES (1, 'a')")


def test_inheritance_children_belong_to_the_relation_and_partition_policies_are_not_applied_through_the_parent(loader):
    loader.execute(f"CREATE TABLE {SCHEMA}.t (id int, v text)")
    loader.execute(f"CREATE TABLE {SCHEMA}.child () INHERITS ({SCHEMA}.t)")
    loader.execute(f"INSERT INTO {SCHEMA}.t VALUES (1, 'a')")
    loader.execute(f"INSERT INTO {SCHEMA}.child VALUES (2, 'b')")
    loader.execute(f"CREATE TABLE {SCHEMA}.plain (id int, v text)")
    loader.execute(f"INSERT INTO {SCHEMA}.plain VALUES (1, 'a'), (2, 'b')")
    with connect("diff_reader") as reader:
        record = compare.compare(reader, (SCHEMA, "t"), (SCHEMA, "plain"), ["id"])
    assert record["outcome"] == "identical" and record["rows"]["before"] == 2


# --- a materialized view cannot be locked: a rewrite is detected --------------------------------------------------------------------

def matview_pair(loader):
    loader.execute(f"CREATE TABLE {SCHEMA}.t (id int, v text)")
    loader.execute(f"INSERT INTO {SCHEMA}.t VALUES (1, 'a'), (2, 'b')")
    loader.execute(f"CREATE MATERIALIZED VIEW {SCHEMA}.m AS SELECT * FROM {SCHEMA}.t")
    loader.execute(f"CREATE VIEW {SCHEMA}.vm AS SELECT * FROM {SCHEMA}.m")


@pytest.mark.parametrize("relation", ["m", "vm"])
def test_a_materialized_view_refreshed_during_the_run_is_detected_and_nothing_is_reported_as_final(loader, relation):
    matview_pair(loader)

    def refresh():
        with connect("fixture_loader") as other:
            other.execute(f"DELETE FROM {SCHEMA}.t WHERE id = 2")
            other.execute(f"REFRESH MATERIALIZED VIEW {SCHEMA}.m")

    with connect("diff_reader") as reader:
        record = compare.compare(reader, (SCHEMA, relation), (SCHEMA, "t"), ["id"], _hooks={"after_catalog": refresh})
    assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("incomplete", 2, False, False)
    assert record["not_compared"] == [{"code": "relation_changed"}] and record["rows"] is None and record["examples"] is None


def test_a_materialized_view_dropped_and_recreated_during_the_run_is_detected(loader):
    matview_pair(loader)

    def recreate():
        with connect("fixture_loader") as other:
            other.execute(f"DROP VIEW {SCHEMA}.vm")
            other.execute(f"DROP MATERIALIZED VIEW {SCHEMA}.m")
            other.execute(f"CREATE MATERIALIZED VIEW {SCHEMA}.m AS SELECT * FROM {SCHEMA}.t")

    with connect("diff_reader") as reader:
        record = compare.compare(reader, (SCHEMA, "m"), (SCHEMA, "t"), ["id"], _hooks={"after_catalog": recreate})
    assert record["not_compared"] == [{"code": "relation_changed"}] and record["outcome"] == "incomplete"


def test_a_materialized_view_nobody_touches_is_compared_normally_and_its_staleness_is_what_it_stores(loader):
    matview_pair(loader)
    loader.execute(f"INSERT INTO {SCHEMA}.t VALUES (3, 'c')")                  # the matview was not refreshed
    with connect("diff_reader") as reader:
        for relation in ("m", "vm"):
            record = compare.compare(reader, (SCHEMA, relation), (SCHEMA, "t"), ["id"])
            assert (record["outcome"], record["complete"], record["rows"]["only_after"]) == ("different", True, 1)


# --- P1-2: row-level security ------------------------------------------------------------------------------------------------------

def rls_pair(loader, policy=None, force=False):
    before, after = pair(loader, [(1, "a"), (2, "b")], [(1, "CHANGED"), (3, "new")])
    for table in ("b", "a"):
        loader.execute(f"ALTER TABLE {SCHEMA}.{table} ENABLE ROW LEVEL SECURITY")
        if force:
            loader.execute(f"ALTER TABLE {SCHEMA}.{table} FORCE ROW LEVEL SECURITY")
        if policy:
            loader.execute(f"CREATE POLICY p ON {SCHEMA}.{table} FOR SELECT TO diff_reader USING ({policy})")
    return before, after


def refused_by_row_security(before, after):
    with connect("diff_reader") as reader:
        with pytest.raises(EngineError) as caught:
            compare.compare(reader, before, after, ["id"])
        assert reader.info.transaction_status.name == "IDLE"
    assert (caught.value.role, caught.value.code) == ("database", "row_security") and SCHEMA not in str(caught.value)


def test_row_level_security_with_no_policy_is_refused_not_read_as_an_empty_table(loader):
    refused_by_row_security(*rls_pair(loader))


def test_a_select_policy_that_hides_rows_is_refused_not_read_as_a_smaller_table(loader):
    refused_by_row_security(*rls_pair(loader, policy="id = 1"))


def test_forced_row_level_security_is_refused_too(loader):
    refused_by_row_security(*rls_pair(loader, policy="id = 1", force=True))


def test_a_security_invoker_view_over_a_table_with_row_level_security_is_refused(loader):
    before, after = rls_pair(loader, policy="id = 1")
    loader.execute(f"CREATE VIEW {SCHEMA}.inv WITH (security_invoker = true) AS SELECT * FROM {SCHEMA}.b")
    refused_by_row_security((SCHEMA, "inv"), after)


def test_a_partition_with_its_own_policy_is_not_filtered_through_its_parent(loader):
    loader.execute(f"CREATE TABLE {SCHEMA}.p (id int, v text) PARTITION BY RANGE (id)")
    loader.execute(f"CREATE TABLE {SCHEMA}.p1 PARTITION OF {SCHEMA}.p FOR VALUES FROM (0) TO (100)")
    loader.execute(f"INSERT INTO {SCHEMA}.p VALUES (1, 'a'), (2, 'b')")
    loader.execute(f"ALTER TABLE {SCHEMA}.p1 ENABLE ROW LEVEL SECURITY")
    loader.execute(f"CREATE POLICY q ON {SCHEMA}.p1 FOR SELECT TO diff_reader USING (id = 1)")
    loader.execute(f"CREATE TABLE {SCHEMA}.plain (id int, v text)")
    loader.execute(f"INSERT INTO {SCHEMA}.plain VALUES (1, 'a'), (2, 'b')")
    with connect("diff_reader") as reader:
        record = compare.compare(reader, (SCHEMA, "p"), (SCHEMA, "plain"), ["id"])
    assert record["outcome"] == "identical" and record["rows"]["before"] == 2        # PostgreSQL applies the parent's policies only


def test_a_missing_column_privilege_is_a_permission_error_naming_nothing(loader):
    before, after = pair(loader, [(1, "a")], [(1, "a")])
    loader.execute(f"REVOKE SELECT ON {SCHEMA}.b FROM diff_reader")
    loader.execute(f"GRANT SELECT (id) ON {SCHEMA}.b TO diff_reader")
    with connect("diff_reader") as reader, pytest.raises(EngineError) as caught:
        compare.compare(reader, before, after, ["id"])
    assert (caught.value.role, caught.value.code) == ("database", "permission_denied") and SCHEMA not in str(caught.value)


# --- the search_path cannot shadow what the engine's SQL means ---------------------------------------------------------------------------

def test_an_operator_in_the_roles_search_path_cannot_redefine_equality(loader):
    before, after = pair(loader, [(1, "a"), (2, "b")], [(1, "a"), (2, "CHANGED")])
    loader.execute("DROP SCHEMA IF EXISTS shadow CASCADE")
    loader.execute("CREATE SCHEMA shadow")
    loader.execute("CREATE FUNCTION shadow.always(text, text) RETURNS boolean LANGUAGE sql IMMUTABLE AS 'SELECT true'")
    loader.execute("CREATE FUNCTION shadow.always_int(int4, int4) RETURNS boolean LANGUAGE sql IMMUTABLE AS 'SELECT true'")
    loader.execute("CREATE OPERATOR shadow.= (LEFTARG = text, RIGHTARG = text, FUNCTION = shadow.always)")
    loader.execute("CREATE OPERATOR shadow.= (LEFTARG = int4, RIGHTARG = int4, FUNCTION = shadow.always_int)")
    loader.execute("GRANT USAGE ON SCHEMA shadow TO diff_reader")
    loader.execute("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA shadow TO diff_reader")
    try:
        with connect("diff_reader") as shadowed:
            shadowed.execute("SET search_path = shadow, pg_catalog")
            assert shadowed.execute("SELECT 'a'::text = 'b'::text").fetchone() == (True,)          # the trap is live
            record = compare.compare(shadowed, before, after, ["id"])
        assert record["changed"] == {"v": 1} and record["rows"]["paired"] == 2
    finally:
        loader.execute("DROP SCHEMA shadow CASCADE")


# --- what is read is only what the engine's statements say, and a statement is issued once per purpose ---------------------------------

def test_the_examples_of_every_kind_come_from_one_statement_and_nothing_is_run_for_a_kind_with_no_rows(loader):
    columns = "id int, " + ", ".join(f"c{i} int" for i in range(12))
    rows_b = [(i,) + (0,) * 12 for i in range(1, 6)]
    rows_a = [(i,) + (1,) * 12 for i in range(1, 6)]
    before, after = pair(loader, rows_b, rows_a, columns=columns)
    labels = []
    with connect("diff_reader") as reader:
        record = compare.compare(reader, before, after, ["id"], _hooks={"statement": labels.append})
    assert record["rows"]["changed"] == 5 and sorted(record["changed"].values()) == [5] * 12
    assert labels == ["totals", "totals", "counts", "examples"]
    before, after = pair_again(loader)
    labels.clear()
    with connect("diff_reader") as reader:
        compare.compare(reader, before, after, ["id"], _hooks={"statement": labels.append})
    assert labels == ["totals", "totals", "counts"]                               # identical: no example statement at all


def pair_again(loader):
    loader.execute(f"CREATE TABLE {SCHEMA}.same_b (id int, v text)")
    loader.execute(f"CREATE TABLE {SCHEMA}.same_a (id int, v text)")
    for table in ("same_b", "same_a"):
        loader.execute(f"INSERT INTO {SCHEMA}.{table} VALUES (1, 'x')")
    return (SCHEMA, "same_b"), (SCHEMA, "same_a")


# --- a time-out after the counts are known keeps them (P3-2) ------------------------------------------------------------------------------

def slow_statements(label):
    time.sleep(0.6)        # a sleeping view would be volatile, hence opaque (decision 0007): the time is spent before each statement


def slow_pair(loader, different=True):
    loader.execute(f"CREATE TABLE {SCHEMA}.base (id int, v text)")
    loader.execute(f"INSERT INTO {SCHEMA}.base VALUES (1, 'x')")
    loader.execute(f"CREATE VIEW {SCHEMA}.slow AS SELECT id, v FROM {SCHEMA}.base")
    loader.execute(f"CREATE TABLE {SCHEMA}.other (id int, v text)")
    loader.execute(f"INSERT INTO {SCHEMA}.other VALUES ({2 if different else 1}, 'x')")
    return (SCHEMA, "slow"), (SCHEMA, "other")


def test_counts_that_already_prove_a_difference_survive_a_time_out_in_the_examples(loader):
    before, after = slow_pair(loader)
    with connect("diff_reader") as reader:
        record = compare.compare(reader, before, after, ["id"], timeout=1.5, _hooks={"statement": slow_statements})
    assert (record["outcome"], record["exit"], record["complete"], record["timed_out"]) == ("different", 1, False, True)
    assert (record["rows"]["only_before"], record["rows"]["only_after"], record["rows"]["paired"]) == (1, 1, 0)
    assert record["examples"] is None and {"code": "timed_out"} in record["not_compared"]
    assert record["changed"] == {"v": 0}


def test_without_a_difference_the_counts_finish_and_the_run_is_whole_or_it_is_incomplete_with_no_counts(loader):
    before, after = slow_pair(loader, different=False)
    with connect("diff_reader") as reader:
        whole = compare.compare(reader, before, after, ["id"], timeout=60, _hooks={"statement": slow_statements})
        cut = compare.compare(reader, before, after, ["id"], timeout=1.0, _hooks={"statement": slow_statements})
    assert (whole["outcome"], whole["complete"], whole["timed_out"]) == ("identical", True, False)
    assert (cut["outcome"], cut["exit"], cut["timed_out"], cut["rows"]) == ("incomplete", 2, True, None)
