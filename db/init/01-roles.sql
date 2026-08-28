-- Roles and rights (KTD2). Run once by the image's init as the bootstrap superuser over the local socket, in the `diff`
-- database. The two login passwords come from the environment (db/entrypoint.sh) and are never written in a file here.
\set ON_ERROR_STOP on
\getenv loader_password TDV_LOADER_PASSWORD
\getenv reader_password TDV_READER_PASSWORD

CREATE ROLE fixture_loader LOGIN PASSWORD :'loader_password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE diff_reader LOGIN PASSWORD :'reader_password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- Nothing is granted to PUBLIC: no role connects, creates temporary objects or creates in `public` unless named here.
REVOKE CONNECT ON DATABASE diff FROM PUBLIC;
REVOKE TEMPORARY ON DATABASE diff FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE diff TO fixture_loader, diff_reader;
-- fixture_loader creates one schema per fixture case (and owns what it creates there).
GRANT CREATE ON DATABASE diff TO fixture_loader;

-- A role without write privileges must not write through functions either (decision 0003). EXECUTE on a function goes to
-- PUBLIC by default, so: (1) functions fixture_loader creates later are closed to PUBLIC (routines: functions and procedures,
-- which may be SECURITY DEFINER), and (2) the built-in large-object functions that create, change or remove data are closed
-- (any role may otherwise create large objects even from a READ WRITE transaction), as is the one that writes WAL messages.
-- tests/test_roles.py enumerates pg_proc, so a lo_* function that a later PostgreSQL adds must be classified there.
ALTER DEFAULT PRIVILEGES FOR ROLE fixture_loader REVOKE EXECUTE ON ROUTINES FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION lo_create(oid), lo_creat(integer), lo_from_bytea(oid, bytea), lo_put(oid, bigint, bytea),
  lo_unlink(oid), lo_truncate(integer, integer), lo_truncate64(integer, bigint), lowrite(integer, bytea) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_logical_emit_message(boolean, text, text, boolean),
  pg_logical_emit_message(boolean, text, bytea, boolean) FROM PUBLIC;

-- diff_reader reads whatever fixture_loader creates later: USAGE on its schemas and SELECT on its tables.
ALTER DEFAULT PRIVILEGES FOR ROLE fixture_loader GRANT USAGE ON SCHEMAS TO diff_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE fixture_loader GRANT SELECT ON TABLES TO diff_reader;
