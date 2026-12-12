# Roles, secrets and the database stack (KTD2)

Decisions taken in M1 where the plan left room, or where this implementation differs from its wording.

1. **No root wrapper for `postgres`.** KTD2 describes a root wrapper that reads the two passwords before the image drops to
   the `postgres` user. The two login passwords must be readable by `dev` (uid of the host user) anyway, so the files in the
   secrets volume are mode 0444, and only `dev`, `postgres` (read-only) and the one-shot `secrets` (writable) mount that volume
   (the compose check enforces it, rendered and on the running containers). The container therefore runs as `postgres` from the
   start, and `db/entrypoint.sh` is an ordinary bash wrapper that reads the files and hands over to `docker-entrypoint.sh`.
2. **The bootstrap superuser's password** is drawn by that wrapper from `/dev/urandom` at each start and exists only in the
   wrapper's and the init server's environment. It is in no file, no compose key and no `docker inspect` output, and the
   superuser cannot log in over the network at all (`pg_hba.conf`: local socket only). Roles are created once (the init scripts
   run on an empty data directory), so a restart does not need the old value.
3. **Secrets image.** `secrets` is a one-shot built from its own tiny image (the pinned base and one script); `/secrets`
   exists in the image owned by the run user, so a new named volume inherits that owner and no root step is needed. The script
   never overwrites a password file (`set -C`), and a second run says "present, kept".
4. **`PGPASSFILE`** is built by the dev image's entrypoint on a tmpfs mounted at `/run/pgpass` (mode 0700, the host uid) from the
   volume, mode 0600, and the environment variable is set in the image so `docker exec` sessions see it. `PGHOST`, `PGPORT`,
   `PGDATABASE=diff` and `PGUSER=diff_reader` are set there too; tests name the role they log in as.
5. **`pg_hba.conf`** (`db/init/00-hba.sh`): `local` superuser trust (inside the container only), every other local login
   rejected, `fixture_loader` and `diff_reader` over the network to database `diff` with SCRAM, everything else rejected.
6. **Rights** (`db/init/01-roles.sql`): both logins are not superuser, create no role or database, and have no replication or
   RLS bypass. Nothing is granted to PUBLIC on the database (CONNECT and TEMPORARY are revoked in separate statements, so
   each has its own control); `fixture_loader` has CONNECT and CREATE on the database (to create one schema per case) and
   nothing on `public`; default privileges for `fixture_loader` give `diff_reader` USAGE on its schemas and SELECT on its
   tables. `diff_reader` has no CREATE or TEMPORARY anywhere. *Corrected in M2 round 2 (decision 0006): "no RLS bypass" does
   not make a read complete, it makes it silent: a table with row-level security would show `diff_reader` fewer rows without
   an error. The engine therefore sets `row_security = off`, and PostgreSQL raises an error where a policy would filter.*
7. **Settings** (`db/init/02-settings.sql`), applied as the superuser: `diff_reader` and `fixture_loader` get
   `statement_timeout` 15 min, `lock_timeout` 10 s and `idle_in_transaction_session_timeout` 5 min; `diff_reader` also gets
   `default_transaction_read_only = on`, as defence in depth only (the role tests begin a READ WRITE transaction to prove the
   privileges, and a control test shows the read-only default alone would answer 25006 instead of 42501). The engine sets its own
   per-statement `statement_timeout` from the run's deadline (M2).
8. **Server settings** are on the command line (`timezone=UTC`, `shared_buffers=128MB`, `max_connections=40`) so that
   1024 MiB holds; the data directory is a named volume that goes with the run project.
9. **Credential policy tests**: `tests/test_credentials.py` (what `dev` sees, including that the passfile is on a tmpfs and
   that no password is in the repo tree) and `tests/infra/test_credentials.sh` (the live view from `oracle` and `postgres`, and
   that no password value or `POSTGRES_PASSWORD` is in any `docker inspect`, the compose config or the postgres log, each with a
   control that a planted leak is seen).

## Review round: what the `diff_reader` guarantee is, and is not

The first version of this decision and of `tests/test_roles.py` treated eight refused statements as the whole write surface.
The M1 review showed two paths it missed, both open to any role from a READ WRITE transaction: large-object creation
(`lo_create`, `lo_from_bytea`) and any function `fixture_loader` creates (EXECUTE on a new function goes to PUBLIC by
default, so a `SECURITY DEFINER` function writes with its owner's rights). Item 6 above ("refused every write") was
therefore wrong as stated; it is corrected here.

10. **The guarantee.** `diff_reader` cannot create, change or remove any table, row, schema, function, procedure, large
    object, role or database object, whatever transaction mode it uses, because it holds no privilege to and EXECUTE is closed
    on everything that would write on its behalf. It is proved from a READ WRITE transaction over TCP, with SQLSTATE 42501.
    The carve-out is the role's own: it can change its own role's settings and password (item 13) and create default-privilege
    entries for itself (`ALTER DEFAULT PRIVILEGES`, a row in `pg_default_acl`); neither touches data, another role or an
    object it does not own.
11. **What closes the function paths** (`db/init/01-roles.sql`):
    - `ALTER DEFAULT PRIVILEGES FOR ROLE fixture_loader REVOKE EXECUTE ON ROUTINES FROM PUBLIC`, so every function and
      procedure the loader creates later is closed to PUBLIC (a loader that wants one open grants it by name; that is the
      owner's decision and visible in the ACL);
    - `REVOKE EXECUTE ... FROM PUBLIC` on the large-object writers `lo_create`, `lo_creat`, `lo_from_bytea`, `lo_put`,
      `lo_unlink`, `lo_truncate`, `lo_truncate64` and `lowrite`; `lo_import` and `lo_export` are already superuser-only in
      PostgreSQL; the readers (`loread`, `lo_get`, `lo_open`, `lo_close`, `lo_lseek`, `lo_lseek64`, `lo_tell`, `lo_tell64`)
      stay open, and `lo_open` for writing needs the object's own rights;
    - `pg_logical_emit_message` (it writes a WAL message; two overloads) is closed too.
    `tests/test_roles.py` enumerates `pg_proc` for every `lo_*` function, `loread` and `lowrite`, and fails unless each is
    classified as writer (closed) or reader (open): a function a later PostgreSQL adds is a failure to classify, not a gap.
12. **Residual, stated honestly.** `diff_reader` can still: take advisory locks, send `NOTIFY` (`pg_notify`), change its own
    session settings (`set_config`), cancel or terminate its own role's sessions, read through `COPY ... TO STDOUT`, and
    consume transaction IDs (`txid_current()`, or any READ WRITE transaction), take `LOCK ... IN ACCESS SHARE MODE` (every
    SELECT takes that lock already, and a held one can delay DDL by `fixture_loader`), call `pg_stat_force_next_flush()`, and
    use `nextval`/`setval` only on sequences it holds privileges on (it holds none: refused with 42501). None of these changes
    stored data; they are side effects, not data writes, and the claim is "cannot change data or objects", not "cannot do
    anything". No extension is installed (the test pins `plpgsql` as the only one), so no `dblink`-style escape exists. A
    function owned by another role stays closed to PUBLIC only through the default-privilege rule above, which covers
    `fixture_loader` (the only other role); a future role that creates functions needs its own `ALTER DEFAULT PRIVILEGES`.
13. **Role defaults are not a guarantee.** A role can `ALTER ROLE` itself: its `statement_timeout`,
    `default_transaction_read_only`, its other settings and its password (a known property of PostgreSQL; no GRANT prevents
    it). Items 7 above sets starting values, and nothing may depend on them: the engine sets its own session settings and its
    own READ ONLY, repeatable-read transaction every run (KTD5, M2), and
    `test_the_refusals_hold_after_the_role_resets_its_own_defaults` shows the privilege refusals hold with the defaults gone.
    The self-password-change belongs in the README's security notes (M3), recorded in the plan's follow-ups.
14. **Healthcheck.** `pg_isready` probes `127.0.0.1`: the image's temporary init server listens on the socket only, so the
    service cannot be healthy before `01-roles.sql` has run. A unit test pins the `-h 127.0.0.1`, and a control removes it.
15. **Password shape.** Login passwords are `tdvpw_` and 48 hex digits, so that a committed log can be searched for the shape
    of a leaked password without knowing a run's value (passwords are per run). `tests/test_credentials.py` scans the whole
    tree, evidence included, for the shape and for this run's two values.
16. **Passfile content.** `dev`'s passfile holds both login roles (the loader and the reader). The M3 command path must
    connect with `diff_reader` only, from a passfile that holds only its entry; recorded as an M3 requirement in the plan.
