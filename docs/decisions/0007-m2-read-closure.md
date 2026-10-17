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
2. **Opaque dependencies make the run incomplete.** *(Round 4: the rule is now a list of known-good things, items 11 to 13; the text below
   is the round-3 denylist and is superseded by them.)* `opaque_dependency` with the side and a class: `function` or `operator`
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
5. **Validation after the run.** *(Round 4: moved before the release of the locks, item 14; the text below is superseded.)* `catalog.unchanged` runs after the transaction, from the committed catalog (a statement of its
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

## Round 4

11. **Functions: an allowlist.** Every function reached from a closure member's stored rule (`:funcid`, `:aggfnoid`, `:winfnoid`,
    `:opfuncid`, `:hashfuncid`, `:negfuncid`, and the function behind every operator named by `:opno`, `:sortop`, `:eqop`, `:opnos`)
    is opaque unless it is in `pg_catalog` and `provolatile = 'i'`, or is in `catalog.TRUSTED_NON_IMMUTABLE`. Classes:
    `function` (outside `pg_catalog`), `stable_function`, `volatile_function`, `operator` (outside `pg_catalog`). A test
    enumerates `pg_proc` and fails if an entry is missing, ambiguous or has another volatility. The ten entries, each stable and
    fixed for the transaction under the settings the engine pins (`TimeZone = UTC`, `DateStyle`, `IntervalStyle`,
    `extra_float_digits`, `bytea_output`; nothing else enters them) and the transaction's start time:
    - `now()`, `transaction_timestamp()`: the transaction's start time.
    - `date(timestamptz)`, `timestamp(timestamptz)`, `time(timestamptz)`, `timestamptz(date)`, `timestamptz(timestamp)`: casts
      that depend only on `TimeZone`.
    - `date_trunc(text, timestamptz)`, `date_part(text, timestamptz)`, `extract(text, timestamptz)`: depend only on `TimeZone`.
    Left out on purpose (opaque, so a view using them is incomplete): `to_char`, `concat`, `concat_ws`, `format` (locale and the
    output functions of arbitrary types), `statement_timestamp` (changes between the engine's statements), `current_setting`,
    `age`, the `timezone(...)` family, `to_timestamp`, `to_date`, `make_timestamptz`, `clock_timestamp`, `timeofday`.
    `SQLValueFunction` nodes (`current_date`, `current_timestamp`, `current_user`, `current_schema`) have no function oid and are
    fixed per transaction or session under the pinned settings.
12. **Types and shape.** (The type part is superseded by decision 0008, round 5: `:vartype` is not exempt inside a view.) A cast to a `reg*` type (`:vartype`, `:consttype`, `:resulttype`, `:funcresulttype`, `:aggtype` naming
    one) reads the live catalog: `reg_type`. A `:consttype`, `:resulttype`, `:funcresulttype` or `:aggtype` outside `pg_catalog`
    (an enum cast, a function returning a composite): `type`. A plain column of a user type (`:vartype`) is not opaque: such
    columns are not compared. The scan is fail-closed: per rule, the count of each node kind (`FUNCEXPR`, the four operator kinds,
    `AGGREF`, `WINDOWFUNC`) must equal the count of its function field, and any field whose name contains `func`, `proc`,
    `handler`, `fnoid`, `opno`, `sortop` or `eqop` must be known; otherwise `unparsed_rule` (`TABLESAMPLE`, a `RANGE` frame with
    an offset). `tests/test_trust.py::test_the_rule_text_the_scan_reads_has_the_shape_the_scan_assumes` pins the shape for the
    pinned PostgreSQL.
13. **Relations: an allowlist.** Readable are kinds `r`, `p`, `v`, `m` outside `pg_catalog`, `information_schema` and any `pg_*`
    schema. Members come from `pg_depend` (which has no entry for a pinned object) and from the `:relid` fields of the rule text
    (which has), so a view over `pg_class` is `system_relation`.
14. **Validation before the release.** The validation runs inside the transaction after the last data statement (`execute`,
    `Session.validate`), from a second connection built from `connection.info.dsn` (the password is not in a dsn: the second
    connection authenticates as the first does only through libpq's environment, `PGPASSFILE`, which is how the tool runs; a
    caller who authenticates another way gets `database_error` from the second connection, never a result). It (a) lists this
    backend's relation locks from `pg_locks` and reports any relation that is not in a recorded closure and is not an index,
    toast table or relation of `pg_catalog`/`information_schema`/`pg_*` (a relation the committed catalog cannot see is
    reported); the data statements lock everything they actually read, so a child attached after the snapshot and read is there,
    and an index never hides its table (the table is locked first); and (b) recomputes the closure of each recorded oid and
    compares the names. The post-run validation of round 3 is gone (it opened the window of the ABA race the reviewer won).
15. **Why a change cannot be made and undone before the validation.** Per fingerprint field, what makes it impossible to change
    and change back while the engine holds its locks (a locked member): `oid` (a drop and recreation needs `ACCESS EXCLUSIVE`, a
    new relation has a new oid); `schema`, `name` (rename: `ACCESS EXCLUSIVE`); `kind` (not alterable in place; recreation);
    `relfilenode` (`TRUNCATE`, rewrite: `ACCESS EXCLUSIVE`; for the one member that cannot be locked, a materialized view, a
    refresh gives a new file number that is never an old one, and it is locked by name before any data is read); rule hash
    (`CREATE OR REPLACE VIEW`: `ACCESS EXCLUSIVE`); columns (`ALTER ... ADD/DROP/RENAME COLUMN`, type change: `ACCESS EXCLUSIVE`; on a
    materialized view the same, before it is locked, is a change of name or type that stays changed or is undone before any data
    is read, and the lock identity is read back from `pg_locks`); child set (`ATTACH`/`INHERIT` take only `SHARE UPDATE
    EXCLUSIVE` on the parent and `ACCESS EXCLUSIVE` on the *unlocked* child, so they can commit; the child they add is read only
    if a data statement reaches it, which locks it, which makes `DETACH`/`NO INHERIT` wait: it is then in this backend's locks,
    which is check (a)). A change made and undone entirely before a data statement reads is not a change of what was read: the
    statement saw the final state, and the fingerprint and the locks say so.
16. **`not_lockable`.** If the engine must lock a member by name (the first `LOCK` did not reach it) and the role may not
    (`InsufficientPrivilege`: an owner's view over a materialized view the role cannot select), the run is incomplete with
    `opaque_dependency`, class `not_lockable`, per side, instead of `permission_denied`: the engine cannot guarantee the state,
    which is not an error in the input. Pinned in section 7 row 17.
17. **Hooks.** `before_validation` (after the last data statement): the place to queue DDL behind the engine's locks.
18. **Statement, reads, locks, snapshot, and what a concurrent committer can still do** (the coverage argument re-derived,
    round 4):

    | Statement | Reads | Protected by | Snapshot | What can commit meanwhile, and what happens |
    |---|---|---|---|---|
    | probe (autocommit) | `pg_class` names, only to choose what to lock | nothing | none | anything; it only decides whether `LOCK` is tried on a name (a wrong guess is `WrongObjectType`: `relation_changed`) |
    | `BEGIN`, `SET LOCAL lock_timeout`, `LOCK TABLE b, a` | nothing | takes `ACCESS SHARE` on both and what they reach (views' bases, children) | none yet | non-blocking DDL (`ATTACH`, `INHERIT`, `CREATE POLICY`, grants): the new child is unlocked until read |
    | `set_config` (settings) | nothing | held locks | **taken here** | as above |
    | `read_relation` x2, closure (members, opaque) x2 | catalog, by SQL | held locks; the snapshot | RR snapshot | the same non-blocking DDL, already visible or not: a child committed before the snapshot is a member and is locked by `hold`; one committed after is not a member and is caught by validation |
    | `hold` | `pg_locks` of this backend; `LOCK`/`SELECT ... LIMIT 0` by name for what is missing | the lock itself, verified by oid | RR snapshot | a rename-swap before the lock locks another relation: the oid is not held, `relation_changed`; a `TRUNCATE`/refresh before the lock of a late-locked member: its file number differs at validation |
    | totals x2, counts, examples | the two relations, by name, through the views' rules | `ACCESS SHARE` on every member reached, taken at parse and kept | RR snapshot | `ATTACH`/`INHERIT`: the planner may include the new child (mixed state): it is locked now and shows in check (a); ordinary DML: invisible |
    | validation (second connection) | committed catalog; `pg_locks` | all locks still held | fresh, per statement | nothing that touches a locked member can commit; a member change that was possible is in the fingerprint |
    | `ROLLBACK` | | | | the locks go; the run is over |

    No path found that this table leaves open for an *ordinary* input. Two things are inherent and stated in section 7: the
    shared lock delays other sessions' DDL for the length of the run, and a materialized view is compared as stored.
