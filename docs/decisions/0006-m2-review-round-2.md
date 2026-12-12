# 0006. M2 review round 2: what `diff_reader` reads is not always what the relation holds

Status: accepted (M2 fix round). Rules: `docs/comparison-rules.md` section 7.

1. **Lock before the snapshot.** `TRUNCATE` and table-rewriting `ALTER TABLE` are not MVCC-safe (manual 13.6). The engine runs
   `BEGIN ... REPEATABLE READ READ ONLY`, then `SET LOCAL lock_timeout` (what remains of the run's deadline) and
   `LOCK TABLE <before>, <after> IN ACCESS SHARE MODE`, and only then the first query (the settings, which takes the snapshot).
   `SET LOCAL` and `LOCK` take no snapshot (manual, "LOCK": run it before any query in RR). The catalog read happens after
   the settings, inside the snapshot, under the lock. A lock that cannot be had before the deadline (or a deadlock) is
   `incomplete` with `timed_out`, never an error and never identical; schema and rows are then `null`.
2. **Materialized views: detect, do not refuse.** *Superseded by decision 0007 (the read closure covers them).* `LOCK` refuses them (42809) and does not reach one through a view. Refusing
   would remove a relation kind R-level requirements include. Instead the transaction reads, from the catalog in the snapshot,
   the `relfilenode` of every materialized view the relation is or reads through (`pg_rewrite`/`pg_depend`, recursive); after
   the data statements and the end of the transaction the committed `relfilenode` is read again. A refresh (non-concurrent),
   truncation or recreation changes or removes it: `relation_changed`, incomplete, nothing the data said is reported.
   `REFRESH ... CONCURRENTLY` is MVCC-safe and keeps the file. The check is conservative (a refresh after the last scan is
   also flagged), never lenient.
3. **Other relation kinds.** Tables, partitioned tables (the lock reaches partitions), inheritance parents (children) and
   views (base tables, recursively) are locked by the one `LOCK TABLE`. Foreign tables are not a supported kind. A partition
   attached or detached during the run is a stated limit (rules section 7, row 10).
4. **Row-level security off.** `row_security = off` is in the engine's settings: PostgreSQL then raises 42501 where a policy
   would filter, instead of filtering silently (verified for tables, forced RLS and `security_invoker` views). The engine
   maps 42501 to `row_security` when the message says "row-level security" and otherwise to `permission_denied`; the message
   is read, never echoed. Under a non-English `lc_messages` a row-security error would be reported as `permission_denied`: still
   an error, never a result. `search_path` is `pg_catalog, pg_temp` and relations are always schema-qualified.
5. **A time-out after the counts (product decision).** When the counts statement has finished, its counts are exact and are
   kept. A difference they show gives `different` (exit 1) with `complete` false and `timed_out` true, and the examples are
   `null`. Without a known difference the outcome is `incomplete` (exit 2) with the counts. Counts not computed are `null`.
   Supersedes decision 0005 item 8 and the wording of plan KTD6.
6. **One statement for all the examples.** Every example kind that has rows (only-before, only-after, duplicates, NULL keys,
   one per changed column) is a numbered, capped branch of one `UNION ALL` statement over one WITH clause, so the join runs
   once for the examples (twice in all with the counts) instead of once per kind and column. A kind with no rows adds no
   branch; with none at all there is no statement. The M3 tested-size run measures both statements.
7. **Test seams.** `_hooks` has `after_catalog` and `statement` (a label per engine statement); both are test-only. The new
   interleaving tests use no seam: a real lock-holder session and a poll of `pg_stat_activity` until the engine waits.
8. **Surrogates** in names (argv bytes under surrogateescape) are `bad_character`.
