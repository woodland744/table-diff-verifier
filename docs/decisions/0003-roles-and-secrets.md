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
   tables. `diff_reader` has no CREATE or TEMPORARY anywhere.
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
