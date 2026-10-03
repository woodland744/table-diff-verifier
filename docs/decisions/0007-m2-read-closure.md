# 0007. The read closure: one structural rule for "what the engine read is what the relation holds"

Status: accepted (M2 fix round 3). Supersedes decision 0006 items 2 and 3 (the matview-only watch) and corrects row 10 of the
round-2 section 7 ("otherwise the state read is one that existed", which was false for `ATTACH PARTITION`/`INHERIT`).
Rules: `docs/comparison-rules.md` section 7.

Round 2 fixed the paths the reviewers found one at a time; round 3 found two more (a partition attached after the snapshot, a
materialized view renamed away and another relation renamed into its name) and one that had been listed as a limit (tables read
through a function in a view). All have one cause: the engine's guarantee covered the two named relations, and a read depends on
more than that.

1. **Closure.** `catalog.read_closure(connection, oid)` returns, in the caller's snapshot, the relations a read depends on:
   the relation; for a view the relations its rewrite rule references (`pg_rewrite`/`pg_depend`), recursively; for every table in
   the set its `pg_inherits` children, recursively; materialized views are leaves (their stored rows are read, their sources are
   not). Per member: oid, schema, name, kind, `relfilenode`, an md5 of its stored rule(s), and its child oids. Equality of two
   closures is equality of all of it. The child set is redundant with the membership (an attached child is a new member), kept
   because a child that is also reachable another way would not change the membership.
2. **Opaque dependencies make the run incomplete.** `opaque_dependency` with the side and a class: `function` or `operator`
   (outside `pg_catalog`), `volatile_function` (builtin with `provolatile = 'v'`), `reading_function` (a short named list of
   builtins that read relations or files), `relkind_<k>` (a member of a kind other than table, partitioned table, view,
   materialized view). Builtins have no `pg_depend` entry (they are pinned), so function and operator oids are read from the
   stored rule text (`:funcid`, `:aggfnoid`, `:opfuncid`, `:winfnoid`, `:opno`). Nothing is read for an opaque side; the schema
   comparison is kept. Ordinary builtins, casts, aggregates, joins and `now()` stay transparent (tested). Defaults, generated
   columns, triggers, constraints: they act on writes, a stored value is read as stored; not part of the closure.
   Consequence for tests: a view that sleeps (`pg_sleep`) is volatile and opaque, so the deadline tests spend the time in the
   `statement` hook, and one test cancels a really long statement (a view over `generate_series`, immutable).
3. **Locks, verified.** `LOCK TABLE` on both inputs before the snapshot (decision 0006). After the closure is read, the engine
   reads `pg_locks` and requires its own `AccessShareLock` on every member of kind r, p, v or m. Missing members are locked by
   name (`LOCK TABLE`, or `SELECT 1 FROM m LIMIT 0` for a materialized view, which `LOCK` refuses) and checked again; one still
   not held is `relation_changed`. Whether a lock landed on the fingerprinted relation is thereby proved by oid, which settles the
   rename-swap of a materialized view (the second read of a name cannot silently be another relation).
4. **Binding.** Data statements keep name binding. It is sufficient because (a) locked relations cannot be renamed, dropped or
   replaced while the locks are held, (b) a materialized view is locked by name and the lock is verified by oid before any data is
   read, and (c) views reach members by oid. The alternative, `oid::regclass` re-resolution inside each statement, would still
   resolve the name with a fresh catalog snapshot and prove less than the `pg_locks` check does.
5. **Validation after the run.** `catalog.unchanged` runs after the transaction, from the committed catalog (a statement of its
   own): both names resolve to the recorded oid and kind, and the closure of each recorded oid equals the recorded closure. Any
   difference makes the run `relation_changed` (nothing it read is reported). The name check is redundant by construction with
   the closure's name field (a relation renamed away has another name in the fingerprint) and is kept as a cheap second view;
   it has no control of its own for that reason. The check is conservative: DDL committed after the locks are released and before
   the validation is also reported.
6. **Coverage argument.** A read differs from the state at the snapshot only through: rows (ordinary MVCC-safe DML: the snapshot);
   a file (`TRUNCATE`, rewrite, refresh: `ACCESS EXCLUSIVE`, waits for a held lock; for the unlocked case the fingerprint's
   `relfilenode`); definition, identity or children (rename, replace, drop and recreate: `ACCESS EXCLUSIVE`; `ATTACH`/`INHERIT`:
   not blocked, in the child sets); a dependency the closure does not hold (opaque, incomplete); what the role may see (row
   security and privileges: errors). Every path is prevented, detected or opaque.
7. **Reasoned, not tested.** `REFRESH MATERIALIZED VIEW CONCURRENTLY` is MVCC-safe (ordinary DML, same file); it needs
   `TEMPORARY`, which `fixture_loader` lacks. Rows of the state: a foreign table cannot be created without a foreign data wrapper
   (superuser). A deadlock on the locks is mapped to a time-out in code and not exercised. The `relkind` opaque class and the
   `operator` class are covered by the SQL but have no dedicated fixture.
8. **Hooks.** `_hooks` gained `after_lock` (after the locks are verified, before the first data statement) next to
   `after_catalog` (after the closure is read, before the locks are completed). A hook can run DDL that commits only where a
   lock cannot hold the window (ATTACH/INHERIT, a materialized view); DDL a held lock would block is tested with a real session
   that is proved to wait (`pg_stat_activity`), never by sleeping.
9. **Row security is told from a privilege by the catalog** (`relrowsecurity`/`relforcerowsecurity` of the closure's
   members, read in a fresh statement after the 42501), not by the English text of the message (decision 0006 item 4
   superseded). Not run: a non-English `lc_messages` (it needs superuser and an installed locale); the catalog path is tested
   directly.
10. **Test hygiene.** Section 7 rows cite `tests/<file>::<test>`; `tests/test_rules_section7.py` checks that every cited
    function exists and that every row claiming a check cites one. `tests/infra/test_commit_order.sh` also watches
    `fixtures/cases/*/case.json`.
