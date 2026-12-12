"""Shared fixtures: connections as each role over the network (KTD2), reached through libpq's standard environment
(PGHOST, PGPORT, PGDATABASE and the PGPASSFILE the dev container builds at start). A test names the role it logs in as;
nothing here is the bootstrap superuser, which cannot log in over the network at all."""

import os

import psycopg
import pytest


def connect(role, autocommit=True, **settings):
    return psycopg.connect(user=role, autocommit=autocommit, connect_timeout=15, **settings)


@pytest.fixture
def reader():
    with connect("diff_reader") as connection:
        yield connection


@pytest.fixture
def loader():
    with connect("fixture_loader") as connection:
        yield connection


@pytest.fixture(scope="session")
def probe_schema():
    """A schema with one table and one row, created by fixture_loader after init (so the default privileges apply)."""
    name = "roles_probe"
    with connect("fixture_loader") as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
        connection.execute(f"CREATE SCHEMA {name}")
        connection.execute(f"CREATE TABLE {name}.t (id integer PRIMARY KEY, v text)")
        connection.execute(f"INSERT INTO {name}.t VALUES (1, 'one')")
        # a function that writes with its owner's rights: EXECUTE on it must not default to PUBLIC (decision 0003)
        connection.execute(f"CREATE FUNCTION {name}.definer_write() RETURNS void LANGUAGE sql SECURITY DEFINER "
                           f"AS $$ INSERT INTO {name}.t VALUES (99, 'definer') $$")
        connection.execute(f"CREATE PROCEDURE {name}.definer_procedure() LANGUAGE sql SECURITY DEFINER "
                           f"AS $$ INSERT INTO {name}.t VALUES (98, 'procedure') $$")
    yield name
    with connect("fixture_loader") as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")


def in_dev_stack():
    return bool(os.environ.get("PGPASSFILE")) and os.path.exists(os.environ["PGPASSFILE"])
