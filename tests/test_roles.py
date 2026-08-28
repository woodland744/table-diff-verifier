"""The roles and rights of KTD2 (R4, R15), each proved by connecting as the role over TCP with its own password.

`diff_reader` is refused every write and every temporary object with SQLSTATE 42501 (insufficient privilege), asserted
exactly and from a READ WRITE transaction: PostgreSQL lets any role begin one, so a read-only default alone could hide a
missing privilege check (it would answer 25006 instead). `default_transaction_read_only` is defence in depth only."""

from pathlib import Path

import psycopg
import pytest
from psycopg import errors

from conftest import connect

INSUFFICIENT_PRIVILEGE = "42501"


def refused(connection, statement):
    """The SQLSTATE a statement is refused with, from inside an explicit READ WRITE transaction."""
    with pytest.raises(psycopg.Error) as caught:
        connection.execute("BEGIN READ WRITE")
        try:
            connection.execute(statement)
        finally:
            connection.execute("ROLLBACK")
    return caught.value.sqlstate


def alter(connection, statement):
    """A role may change its own defaults (and password); PostgreSQL needs a READ WRITE transaction to do it here."""
    connection.execute("BEGIN READ WRITE")
    connection.execute(statement)
    connection.execute("COMMIT")


def test_a_fresh_diff_reader_session_is_read_only_by_default(reader):
    assert reader.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
    assert reader.execute("SELECT current_user").fetchone() == ("diff_reader",)


# The large-object functions that create, change or remove data (decision 0003). EXECUTE on them is revoked from PUBLIC, and
# the test below enumerates pg_proc so that a new lo_* function in a later PostgreSQL is a failure to classify, not a gap.
LARGE_OBJECT_WRITERS = {"lo_create": "0", "lo_creat": "-1", "lo_from_bytea": "0, 'x'::bytea", "lo_put": "0, 0, 'x'::bytea",
                        "lo_unlink": "0", "lo_truncate": "0, 0", "lo_truncate64": "0, 0::bigint", "lowrite": "0, 'x'::bytea",
                        "lo_import": "'/etc/hostname'", "lo_export": "0, '/tmp/x'"}
# lo_* functions that do not write (reading, positioning, closing; lo_open needs the object's own rights to write)
LARGE_OBJECT_READERS = {"lo_close", "lo_get", "lo_lseek", "lo_lseek64", "lo_open", "lo_tell", "lo_tell64", "loread"}


@pytest.mark.parametrize("statement", [
    "INSERT INTO roles_probe.t VALUES (2, 'two')",
    "UPDATE roles_probe.t SET v = 'x'",
    "DELETE FROM roles_probe.t",
    "TRUNCATE roles_probe.t",
    "CREATE TABLE roles_probe.fresh (x integer)",
    "CREATE TABLE public.fresh (x integer)",
    "CREATE TEMP TABLE scratch (x integer)",
    "CREATE SCHEMA mine",
    "SELECT roles_probe.definer_write()",
    "CALL roles_probe.definer_procedure()",
    *[f"SELECT {name}({args})" for name, args in sorted(LARGE_OBJECT_WRITERS.items())],
    "SELECT pg_logical_emit_message(true, 'x', 'y'::text)",
])
def test_diff_reader_is_refused_every_write_and_every_temporary_object_with_42501(reader, probe_schema, statement):
    assert refused(reader, statement) == INSUFFICIENT_PRIVILEGE


def test_the_read_only_default_alone_would_answer_a_different_sqlstate(reader, probe_schema):
    """The control for the test above: inside a read-only transaction the same INSERT is refused with 25006, so a test that
    did not begin READ WRITE would not have proved the privilege."""
    with pytest.raises(psycopg.Error) as caught:
        reader.execute("INSERT INTO roles_probe.t VALUES (2, 'two')")
    assert caught.value.sqlstate == "25006"


def test_diff_reader_can_select_a_table_fixture_loader_created_after_init(reader, probe_schema):
    assert reader.execute("SELECT id, v FROM roles_probe.t").fetchall() == [(1, "one")]


def test_diff_reader_cannot_read_a_schema_it_was_not_granted(loader, reader):
    """Default privileges are for fixture_loader's objects only: a table another role owns stays closed."""
    with connect("fixture_loader") as other:
        other.execute("DROP SCHEMA IF EXISTS closed CASCADE")
        other.execute("CREATE SCHEMA closed")
        other.execute("CREATE TABLE closed.t (x integer)")
        other.execute("REVOKE ALL ON SCHEMA closed FROM diff_reader")
        try:
            with pytest.raises(errors.InsufficientPrivilege):
                reader.execute("SELECT * FROM closed.t")
        finally:
            other.execute("DROP SCHEMA closed CASCADE")


def test_diff_reader_has_no_temporary_privilege_on_the_database(reader):
    assert reader.execute("SELECT has_database_privilege('diff_reader', 'diff', 'TEMPORARY')").fetchone() == (False,)
    assert reader.execute("SELECT has_database_privilege('diff_reader', 'diff', 'CREATE')").fetchone() == (False,)
    assert reader.execute("SELECT has_database_privilege('diff_reader', 'diff', 'CONNECT')").fetchone() == (True,)


def test_diff_reader_timeouts_are_the_ones_set_as_superuser(reader):
    found = {name: reader.execute(f"SHOW {name}").fetchone()[0]
             for name in ("statement_timeout", "lock_timeout", "idle_in_transaction_session_timeout")}
    assert found == {"statement_timeout": "15min", "lock_timeout": "10s", "idle_in_transaction_session_timeout": "5min"}


def test_fixture_loader_creates_in_its_own_schemas_and_not_in_public(loader):
    loader.execute("DROP SCHEMA IF EXISTS own CASCADE")
    loader.execute("CREATE SCHEMA own")
    try:
        loader.execute("CREATE TABLE own.t (x integer)")
        assert refused(loader, "CREATE TABLE public.nope (x integer)") == INSUFFICIENT_PRIVILEGE
    finally:
        loader.execute("DROP SCHEMA own CASCADE")


def test_fixture_loader_cannot_create_temporary_objects_either(loader):
    assert refused(loader, "CREATE TEMP TABLE scratch (x integer)") == INSUFFICIENT_PRIVILEGE


def test_neither_login_role_is_a_superuser_or_can_create_roles(reader):
    rows = reader.execute("SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls FROM pg_roles "
                          "WHERE rolname IN ('diff_reader', 'fixture_loader') ORDER BY 1").fetchall()
    assert rows == [("diff_reader", False, False, False, False, False), ("fixture_loader", False, False, False, False, False)]


@pytest.mark.parametrize("role", ["diff_reader", "fixture_loader"])
def test_no_role_logs_in_with_an_empty_or_a_wrong_password(role):
    for password in ("", "wrong-password"):
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(user=role, password=password, passfile="/nonexistent", connect_timeout=15)


def test_the_bootstrap_superuser_cannot_log_in_over_the_network():
    """Refused by pg_hba.conf itself, so no password, not even the right one, would help."""
    with pytest.raises(psycopg.OperationalError) as caught:
        psycopg.connect(user="postgres", password="postgres", passfile="/nonexistent", connect_timeout=15)
    assert "pg_hba.conf" in str(caught.value)


def test_a_login_role_reaches_only_the_diff_database():
    """With its own correct password, so that only pg_hba.conf can be what refuses it."""
    password = Path("/secrets/diff_reader.pw").read_text("ascii")
    with pytest.raises(psycopg.OperationalError) as caught:
        psycopg.connect(user="diff_reader", dbname="postgres", password=password, passfile="/nonexistent", connect_timeout=15)
    assert "pg_hba.conf" in str(caught.value)


def test_a_connection_with_pgpassword_unset_authenticates_through_the_tmpfs_passfile(reader):
    import os

    assert "PGPASSWORD" not in os.environ and os.environ["PGPASSFILE"].startswith("/run/pgpass/")
    assert reader.execute("SELECT 1").fetchone() == (1,)


def test_every_large_object_function_of_this_postgresql_is_classified_and_the_writers_are_closed(reader):
    found = reader.execute("SELECT proname, has_function_privilege('diff_reader', p.oid, 'EXECUTE') FROM pg_proc p "
                           "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'pg_catalog' "
                           "AND (proname ~ '^lo_' OR proname IN ('loread', 'lowrite'))").fetchall()
    names = {name for name, _ in found}
    assert names == set(LARGE_OBJECT_WRITERS) | LARGE_OBJECT_READERS, sorted(names ^ (set(LARGE_OBJECT_WRITERS) | LARGE_OBJECT_READERS))
    assert {name for name, can in found if can and name in LARGE_OBJECT_WRITERS} == set()
    assert {name for name, can in found if not can and name in LARGE_OBJECT_READERS} == set()


def test_a_function_fixture_loader_creates_later_is_not_executable_by_public_or_diff_reader(loader, reader, probe_schema):
    loader.execute("CREATE FUNCTION roles_probe.fresh_function() RETURNS integer LANGUAGE sql AS 'SELECT 1'")
    try:
        assert reader.execute("SELECT has_function_privilege('diff_reader', 'roles_probe.fresh_function()', 'EXECUTE')").fetchone() == (False,)
        acl = reader.execute("SELECT proacl::text FROM pg_proc WHERE oid = 'roles_probe.fresh_function()'::regprocedure").fetchone()[0]
        assert acl == "{fixture_loader=X/fixture_loader}"      # no "=X/" entry for PUBLIC
    finally:
        loader.execute("DROP FUNCTION roles_probe.fresh_function()")


def test_what_remains_executable_is_exactly_what_decision_0003_lists_as_residual(reader):
    """Not data writes: advisory locks, NOTIFY and session settings. Pinned so that a change to the residual is visible."""
    assert reader.execute("SELECT pg_notify('c', 'x') IS NOT NULL").fetchone() is not None
    assert reader.execute("SELECT pg_try_advisory_lock(1)").fetchone() == (True,)
    assert reader.execute("SELECT set_config('application_name', 'probe', false)").fetchone() == ("probe",)
    extensions = [row[0] for row in reader.execute("SELECT extname FROM pg_extension ORDER BY 1").fetchall()]
    assert extensions == ["plpgsql"]


def test_the_refusals_hold_after_the_role_resets_its_own_defaults(reader, probe_schema):
    """A role may ALTER ROLE itself (its defaults and its password): defaults are a start, privileges are the guarantee."""
    names = ("default_transaction_read_only", "statement_timeout", "lock_timeout", "idle_in_transaction_session_timeout")
    before = {n: reader.execute(f"SHOW {n}").fetchone()[0] for n in names}
    try:
        alter(reader, "ALTER ROLE diff_reader SET default_transaction_read_only = off")
        alter(reader, "ALTER ROLE diff_reader SET statement_timeout = 0")
        with connect("diff_reader") as fresh:
            assert fresh.execute("SHOW default_transaction_read_only").fetchone() == ("off",)
            assert fresh.execute("SHOW statement_timeout").fetchone() == ("0",)
            for statement in ("INSERT INTO roles_probe.t VALUES (2, 'two')", "SELECT lo_create(0)", "SELECT roles_probe.definer_write()",
                              "CREATE TEMP TABLE scratch (x integer)"):
                assert refused(fresh, statement) == INSUFFICIENT_PRIVILEGE, statement
    finally:
        for name, value in before.items():
            alter(reader, f"ALTER ROLE diff_reader SET {name} = '{value}'")


def test_the_database_is_ready_with_both_roles_when_it_answers_over_tcp(reader):
    assert reader.execute("SELECT count(*) FROM pg_roles WHERE rolname IN ('diff_reader', 'fixture_loader')").fetchone() == (2,)
