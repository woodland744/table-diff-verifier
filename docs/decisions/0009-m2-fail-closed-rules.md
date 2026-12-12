# 0009: M2 review round 6 (a fail-closed read of the stored rule; composites; the examples' savepoint)

Status: accepted for M2. Corrects decision 0008 item 4 (settings) in place and supersedes 0008 item 2 for composite types.

## Direction (orchestrator decision, recorded as given)

Round 6 is the sixth round on the view read path, and every round the reviewer found one more thing a stored rule can reach.
Stop enumerating what is dangerous; enumerate what is known safe and refuse the rest. The reviewer's round-5 findings were:
P1-1 `JSON_VALUE(... RETURNING enum)` keeps its type in `:typid`, which was not a type root, and the scan had no list of the node
kinds it knows; P1-2 a composite's shape is live (`record_out` reads the current definition, nothing locks the type, `ALTER TYPE
... ADD ATTRIBUTE` committed in the window gave identical, complete); P2 after a server-side cancellation of the examples the
transaction is aborted and the run ended in `database_error`; P3-1 `timezone_abbreviations` and `array_nulls` were not pinned.

## Decisions

1. **Node tags and fields are an allowlist** (`catalog.ALLOWED_TAGS`, `ALLOWED_FIELDS`). A rule is read only if every `{TAG` in its
   stored text is on the first and every `:field` on the second; anything else is `unparsed_rule`. `typid` is refused as a
   consequence (it is on `REFUSED_FIELDS`, with the other fields of the SQL/JSON, XML and table-sample nodes), not as a one-off.
   The roots of the type scan (round 5, decision 0008) are unchanged: a field name ending in `type`, `typeid` or `types`, now
   always a field on the list. The lists were made from the node tags and fields in every stored rule of the pinned server's
   catalog (its own views) plus a corpus of ordinary SQL (`tests/test_nodes.py::COMPLETE`) and of constructs that are refused
   (`REFUSED`); `test_every_node_tag_and_field_the_server_emits_in_the_catalog_and_the_corpus_is_allowed_or_explicitly_refused`
   fails if the server emits a tag or field that is neither allowed nor explicitly refused, and
   `test_every_allowed_or_refused_tag_and_field_was_seen...` fails if a list holds an entry nothing exercised. PostgreSQL
   publishes no list of node tags a parser can emit that a test could read, so the server's catalog and the corpus are the nearest
   practical proxy; a tag that no corpus view emits is not on the list, which is the fail-closed side. A construct that is new in
   a later PostgreSQL release is refused until its tag and fields are audited.
2. **What the allowlist refuses that worked before** (the round-6 red log, `m2-r6-red-first.log`, shows `json_value`, `json_query`,
   `json_exists` and `is json predicate` read as complete and `different` in round 5; `xmlelement` was already incomplete there, with class
   `type`, and is now `unparsed_rule`; corrected in round 7): the SQL/JSON functions `JSON_VALUE`, `JSON_QUERY`,
   `JSON_EXISTS`, the `IS JSON` predicate and the JSON constructors `JSON_OBJECT` and the like (their node kinds), `JSON_TABLE`,
   XML constructors (`XMLELEMENT`, ...), and `TABLESAMPLE` (refused before too). Not exercised by the corpus and therefore not
   on the list, so refused: `GROUPING(...)` in a view, a view with `FOR UPDATE/SHARE`, a whole-row reference to an inheritance child
   converted to its parent, `MERGE`/`ON CONFLICT` parts (not in a view), and everything a later PostgreSQL release adds. Ordinary
   SQL is unchanged: `tests/test_nodes.py::COMPLETE` (CTEs including recursive, `VALUES`, set operations, `DISTINCT ON`, grouping
   and `ROLLUP`, windows, `CASE`, `COALESCE`/`GREATEST`, `IS DISTINCT FROM`, `IN`/`ANY`/`EXISTS`, scalar and lateral subqueries,
   joins with `USING`, boolean tests, `COLLATE`, array subscripts, row comparison, set-returning functions, cast chains,
   `ROW(...)::text`) all stay complete.
3. **Composites are fingerprinted, not refused.** Every composite type the rules reach (a user composite, a table's rowtype, the
   attribute types of both, recursively) is listed in the closure with `(oid, md5 of its pg_attribute rows)`: attnum, name, type,
   typmod, `attisdropped` **and the row's `xmin`**, dropped rows included. The closure is compared with the one read again from
   the committed catalog under the locks (`catalog.unchanged`), so a composite changed in the window is `relation_changed`. Why
   `xmin`: a change made and undone (add an attribute and drop it, rename an attribute and rename it back) leaves the same visible
   columns but writes new row versions, whose `xmin` can never repeat; dropped attributes stay as rows, so an add and drop is
   visible even without it (both are tested). The composite's relation cannot be locked (`LOCK TABLE` refuses a type, and a
   table that is only a column type is not in the closure), so nothing stops the change; detection is what is available, and it
   is the same mechanism as the other changes the locks cannot prevent. It is small (one query, one field of `Closure`) and needs
   no new machinery. Composite column types of plain tables and table rowtypes are covered because the roots are every type field
   of every rule and the walk goes through domains, arrays, ranges and attributes. The cost: a benign `ALTER TABLE ... SET
   STATISTICS`/`SET NOT NULL` on the table behind a rowtype also writes a new `pg_attribute` row and is reported as
   `relation_changed` (conservative). No fixture case compares a composite column (composite columns of tables are not compared,
   `unsupported_type`), so no expectation changes.
4. **P2: a savepoint around the examples, not the pid read alone.** The pid is now read in the statement that takes the snapshot
   (`Session.settings`), and the examples run in `SAVEPOINT examples`, rolled back to on a time-out. Reading the pid early alone would
   have stopped the `InFailedSqlTransaction` but would have left an aborted transaction, and an aborted transaction has already
   released its locks (observed: `pg_locks` lists nothing for its pid): the validation would then find the run's locks missing and
   report `relation_changed`, which is wrong for a run whose counts were read under locks and a snapshot. With the savepoint an
   error aborts only the subtransaction; the locks the run took before it, and the snapshot, stay. The control removes the
   `SAVEPOINT`. `test_examples_cancelled_by_the_server_keep_the_counts_that_prove_a_difference` uses a real server-side cancellation
   (`pg_sleep` under the remaining time) and asserts `different`, exit 1, `timed_out`, and the exact counts.
5. **P3-1: both settings are pinned** (`timezone_abbreviations = Default`, `array_nulls = on`), each with a test that changes the
   role's value and requires the identical record. Decision 0008 item 4 is corrected in place.
6. **The reasons are pinned** (sections below): `tests/test_nodes.py::test_the_decision_names_a_reason_for_every_allowed_node_tag_audited_type_and_pinned_setting_and_no_other`
   requires a row for every allowed tag, every audited type group and every pinned setting, and no other.

## Why the output of each allowed thing cannot change between the snapshot and the read

The question for each entry: does its value depend on the live catalog, a session setting or a lock the engine does not hold?
"Judged" means another scan of the closure query refuses the view unless the oids it names are known safe.

## Node tags

| Tag | Reason |
|---|---|
| `QUERY` | structure only; its relations are members of the closure (locked, fingerprinted) |
| `RANGETBLENTRY` | names a relation by oid (`:relid`, a member, locked) or a subquery, function, join, values list or CTE |
| `RANGETBLREF` | an index into the range table |
| `RANGETBLFUNCTION` | a function in `FROM`: its function node is judged |
| `RTEPERMISSIONINFO` | privilege bookkeeping; a changed grant is a permission error, never a different value |
| `ALIAS` | names only |
| `FROMEXPR` | the join tree |
| `JOINEXPR` | join type and quals, whose expressions are judged |
| `TARGETENTRY` | an output expression and its name |
| `SORTGROUPCLAUSE` | an ordering or grouping: the operator (`sortop`, `eqop`) is judged |
| `WINDOWCLAUSE` | a window definition: its operators are judged; a `RANGE` offset frame is refused through its fields |
| `SETOPERATIONSTMT` | UNION/INTERSECT/EXCEPT: column types are roots, judged |
| `COMMONTABLEEXPR` | a CTE: its query is part of the rule |
| `GROUPINGSET` | ROLLUP/CUBE/GROUPING SETS: structure |
| `VAR` | a column of a closure member (locked, columns fingerprinted); `vartype` is a root, judged, composites fingerprinted |
| `CONST` | a literal stored in the rule (the rule hash is fingerprinted); `consttype` is a root, judged |
| `PARAM` | the output of a sublink or subplan, never an external parameter in a stored rule |
| `FUNCEXPR` | the function is judged: immutable `pg_catalog`, or one of the ten audited stable functions |
| `OPEXPR` | the operator's function is judged |
| `DISTINCTEXPR` | `IS DISTINCT FROM`: its operator is judged |
| `NULLIFEXPR` | its operator is judged |
| `SCALARARRAYOPEXPR` | `= ANY (...)`: its operator is judged |
| `BOOLEXPR` | AND/OR/NOT over its arguments |
| `SUBLINK` | a subquery: its relations and functions are in the same rule or closure |
| `AGGREF` | the aggregate function is judged (`aggfnoid`), its argument types are roots |
| `WINDOWFUNC` | the window function is judged (`winfnoid`) |
| `SUBSCRIPTINGREF` | array subscripting: the container and element types are roots and judged; the handler is `array_subscript_handler` or `jsonb_subscript_handler`, both immutable `pg_catalog` functions that read only their own arguments (round 7: the round-6 text named the first only) |
| `RELABELTYPE` | a binary-compatible relabelling: no code runs |
| `COERCEVIAIO` | text input and output of the types: every type it names is a root, judged, and the input functions' settings are pinned |
| `ARRAYCOERCEEXPR` | an element-wise coercion: its element expression is part of the rule |
| `COLLATEEXPR` | names a collation by oid: a collation's behaviour does not change while an object depends on it |
| `CASEEXPR` | evaluates its arguments |
| `CASEWHEN` | one branch of a `CASE` |
| `CASETESTEXPR` | the value being tested by a simple `CASE` |
| `ARRAYEXPR` | builds an array: the element type is a root |
| `ROWEXPR` | builds a row: the row type is a root (`record` is an audited container; a named composite is fingerprinted) |
| `ROWCOMPAREEXPR` | row comparison: its operators (`opnos`) are judged; `opnos` are judged; the stored `:opfamilies` are not: the executor looks up the btree comparison function in them (`get_opfamily_proc`), so they are read at run time. Safe today only because a non-`pg_catalog` operator family needs a superuser to create and the parser picks the builtin one; v0.1.1: require every `:opfamilies` oid to be in `pg_catalog` (round 7: the round-6 text said they were used at parse time only) |
| `COALESCEEXPR` | evaluates its arguments |
| `MINMAXEXPR` | `GREATEST`/`LEAST`: compares with the type's default operator class, so every argument type is judged (a user type is opaque) |
| `SQLVALUEFUNCTION` | `current_date`, `current_time`, `current_timestamp`, `localtime`, `localtimestamp`: fixed per transaction under the pinned `TimeZone` (on PostgreSQL 16 and later `current_user`, `session_user`, `current_schema` and the like are `FUNCEXPR`s, stable and refused; round 7 corrected the round-6 list) |
| `NULLTEST` | `IS NULL` |
| `BOOLEANTEST` | `IS TRUE` and the like |
| `COERCETODOMAIN` | a coercion to a domain runs its constraints: the domain is outside `pg_catalog`, so the `type` rule refuses it before this tag matters |
| `FIELDSELECT` | selects an attribute by number from a composite: the composite's shape is fingerprinted, so a renumbering is detected |

## Types

| Type | Reason |
|---|---|
| `immutable builtin types` | `pg_catalog` types whose input and output functions are immutable: they read only their own bytes (`numeric`, `text`, `int*`, `float*`, `bool`, `uuid`, `json`, `jsonb`, `bytea`, `bit`, `inet`, `oid`, ...); the settings that enter them are pinned or marked immutable (`extra_float_digits` is pinned) |
| `domain` | a container: its base type is judged; its constraints run only on a coercion to it, which is refused |
| `array` | a container: `array_in`/`array_out` only call the element type's functions (the element is judged), and `array_nulls` is pinned |
| `composite` | a container: its attribute types are judged and its shape (including dropped attributes, with `xmin`) is fingerprinted and validated under the locks |
| `date` | `date_in`/`date_out` depend on `DateStyle`, pinned |
| `time` | `time_in`/`time_out` depend on `DateStyle` and `timezone_abbreviations`, both pinned |
| `timetz` | as `time`, and on `TimeZone`, pinned |
| `timestamp` | depends on `DateStyle` and `timezone_abbreviations` (a zone in the text is dropped but parsed), pinned |
| `timestamptz` | depends on `TimeZone`, `DateStyle` and `timezone_abbreviations`, pinned |
| `interval` | depends on `IntervalStyle` and `DateStyle`, pinned |
| `record` | an audited container: `record_out` prints each field with that field's own output function; the fields' types are roots, judged |
| `daterange` | `range_out` of `date`: the element is judged |
| `tsrange` | `range_out` of `timestamp` |
| `tstzrange` | `range_out` of `timestamptz` |
| `int4range` | `range_out` of `int4` |
| `int8range` | `range_out` of `int8` |
| `numrange` | `range_out` of `numeric` |
| `datemultirange` | `multirange_out` of `daterange` |
| `tsmultirange` | `multirange_out` of `tsrange` |
| `tstzmultirange` | `multirange_out` of `tstzrange` |
| `int4multirange` | `multirange_out` of `int4range` |
| `int8multirange` | `multirange_out` of `int8range` |
| `nummultirange` | `multirange_out` of `numrange` |

Refused on purpose (`pg_catalog`, not transparent; pinned in `tests/test_types.py`): `aclitem` (reads role names), `money`
(`lc_monetary`), `xml`, the `reg*` family (live catalog, matched by oid), the polymorphic pseudo-types; and every enum, user base
type and range over a user type.

## Settings

| Setting | Reason |
|---|---|
| `TimeZone` | `UTC`: timestamptz input and output, `date_trunc`, the audited stable functions |
| `DateStyle` | `ISO, MDY`: date and time input and output |
| `extra_float_digits` | `1`: float output |
| `bytea_output` | `hex` |
| `IntervalStyle` | `postgres` |
| `row_security` | `off`: a policy raises instead of filtering |
| `search_path` | `pg_catalog, pg_temp`: the engine's own operators and names resolve there |
| `jit` | `off`: not a semantic setting; avoids compiling the closure query on every read |
| `timezone_abbreviations` | `Default`: what `IST` means in the input functions of the date and time types (round 6) |
| `array_nulls` | `on`: whether the text `NULL` in an array literal is a null (round 6) |
| `quote_all_identifiers` | `off`: `quote_ident`, an immutable `pg_catalog` function, quotes every name when it is on (reviewer P3-1, round 7) |
| `gin_fuzzy_search_limit` | `0`: a nonzero limit makes a GIN index scan return a random subset of its matches (found by the settings audit, round 7) |

## Session settings audit (round 7)

Every setting that a role default, a database default or a connection request can set (`pg_settings.context` of `user`, `superuser`, `backend` or
`superuser-backend`: 206 that a superuser sees on the pinned server, 202 of them shown to `diff_reader`, plus five that no role can list) is either
pinned (the Settings table above) or named here with the reason it cannot change a compared value. Settings the server fixes at start (`postmaster`,
`sighup`, `internal`) cannot be changed by a role. The audit found one setting that could change a value: `quote_all_identifiers` (reviewer P3-1), which
changes `quote_ident`, an immutable `pg_catalog` function. It also found `gin_fuzzy_search_limit`, which makes a GIN index scan return a random subset
when it is not 0; it is pinned too (a defence in depth: no test reproduces a changed result).

What is checked, and what is not (corrected in round 7, reviewer P3-1; the round-7 text claimed more): `tests/test_settings_audit.py` reads `pg_settings`
as `diff_reader` and fails for a shown setting that is neither pinned nor named here and for a name here that is no setting. `pg_settings` hides two
groups from that role: superuser-only settings (`session_preload_libraries`, `dynamic_library_path`, `extension_control_path`, `output_plugin_libraries`) and the settings flagged `NO_SHOW_ALL`, hidden from
every role (`default_with_oids`, `role`, `seed`, `session_authorization`, `ssl_renegotiation_limit`). `tests/infra/test_settings_universe.sh` reads the first group as the
bootstrap superuser and compares the whole server with these tables. The five hidden from every role cannot be listed by `pg_settings`: they are named in
both tests (each must exist and must not show in `pg_settings`). The list was first written from the PostgreSQL source with four names and was already
incomplete (M3 review of this decision, P3-A, reproduced with `pg_settings_get_flags` on 18.6): `ssl_renegotiation_limit` is `NO_SHOW_ALL`, role-settable
and was named nowhere (its range is 0..0, so it is a no-op and no compared value can change). `is_superuser` is also `NO_SHOW_ALL` but is `internal`:
no role can set it, so it is not in the lists. The list is therefore a reviewed enumeration, not a proof: a release that adds a `NO_SHOW_ALL` setting
is not noticed (v0.1.1 below enumerates it mechanically). Two more classes never show in a fresh session's `pg_settings` and are not enumerated by the
tests: custom placeholders (`ALTER ROLE ... SET app.x = ...`, flagged `NO_SHOW_ALL`) and the settings an extension defines (`plpgsql.*` appears only
once the library is loaded in the session). Neither changes a compared value, because the rules refuse `current_setting` and every function outside
`pg_catalog`. `local_preload_libraries` and `session_preload_libraries` name libraries that must already be in
the server's plugin directory; that is the operator's trust, not audited further.

| Category | Settings | Reason |
|---|---|---|
| Client Connection Defaults / Locale and Formatting | `client_encoding` | converts the text sent to the client; counts and comparisons are computed on the server. It does break runs, with errors and never a wrong verdict (reviewer P3-3, reproduced: `SQL_ASCII` gives `key: missing_column`, exit 3, because psycopg returns names as bytes; `LATIN1` with a key it cannot represent gives `database_error`). v0.1.1: connect with `client_encoding=UTF8` |
| Client Connection Defaults / Locale and Formatting | `default_text_search_config` | read only by the stable text-search functions, which are refused; `tsvector` and `tsquery` are not transparent types |
| Client Connection Defaults / Locale and Formatting | `icu_validation_level` | checks a collation's locale name when it is created |
| Client Connection Defaults / Locale and Formatting | `lc_messages` | the language of messages; the engine reads no message |
| Client Connection Defaults / Locale and Formatting | `lc_monetary` | read by `money` (refused) and the stable formatting functions (refused) |
| Client Connection Defaults / Locale and Formatting | `lc_numeric` | read by `to_char` and the other stable formatting functions (refused); the text input and output of the numeric types always use the C locale |
| Client Connection Defaults / Locale and Formatting | `lc_time` | read by `to_char` and the other stable formatting functions (refused) |
| Client Connection Defaults / Shared Library Preloading | `local_preload_libraries` | loads a library the server's operator has installed in its plugin directory; the role cannot add a file, so this is the same trust as any installed extension (not audited further) |
| Client Connection Defaults / Statement Behavior | `check_function_bodies`, `createrole_self_grant`, `default_table_access_method`, `default_tablespace`, `default_toast_compression`, `gin_pending_list_limit`, `temp_tablespaces` | storage and DDL defaults: nothing is created in a read-only transaction |
| Client Connection Defaults / Statement Behavior | `client_min_messages`, `idle_in_transaction_session_timeout`, `idle_session_timeout`, `lock_timeout`, `statement_timeout`, `transaction_timeout` | timeouts and message levels: a run ends or a message is written, no value changes |
| Client Connection Defaults / Statement Behavior | `default_transaction_deferrable`, `default_transaction_isolation`, `default_transaction_read_only`, `transaction_deferrable`, `transaction_isolation`, `transaction_read_only` | transaction defaults: the engine opens its own `REPEATABLE READ READ ONLY` transaction |
| Client Connection Defaults / Statement Behavior | `event_triggers`, `session_replication_role` | trigger and event behaviour: nothing is written; a view's `_RETURN` rule applies in every role |
| Client Connection Defaults / Statement Behavior | `restrict_nonsystem_relation_kind` | `restrict_nonsystem_relation_kind`: refuses access to some relation kinds, an error and not a value |
| Client Connection Defaults / Statement Behavior | `xmlbinary`, `xmloption` | `xml` and its functions are refused |
| Connections and Authentication / Authentication | `md5_password_warnings`, `password_encryption`, `scram_iterations` | how a password is hashed or warned about; no query reads them |
| Connections and Authentication / TCP Settings | `client_connection_check_interval`, `tcp_keepalives_count`, `tcp_keepalives_idle`, `tcp_keepalives_interval`, `tcp_user_timeout` | the transport of the connection; no value is read through them |
| Developer Options | `allow_in_place_tablespaces`, `allow_system_table_mods`, `backtrace_functions`, `debug_discard_caches`, `debug_logical_replication_streaming`, `debug_parallel_query`, `jit_debugging_support`, `jit_dump_bitcode`, `jit_expressions`, `jit_profiling_support`, `jit_tuple_deforming`, `trace_notify`, `trace_sort`, `wal_consistency_checking` | debugging and testing aids of the server: they add checks, delays or logging, or allow what is already forbidden to a superuser, and no value of a read changes |
| Developer Options | `ignore_checksum_failure`, `zero_damaged_pages` | **not harmless on a damaged page** (reviewer P3-4, reasoned, not reproduced: it needs corruption): the read then returns zeroed or unverified rows where it would have raised an error, so rows could vanish silently. Both are superuser settings, so the role cannot pin them with `set_config`. v0.1.1: read `current_setting` of both at the start of a run and refuse when either is on |
| Developer Options | `ignore_system_indexes` | reads the catalogs without their indexes: the same rows, more slowly |
| Developer Options | `post_auth_delay` | sleeps at connection start |
| Error Handling | `exit_on_error` | ends the session at the first error: an error, never a value |
| Lock Management | `deadlock_timeout` | how long a lock wait runs before the deadlock check; the outcome is a time-out or an error, never a different value |
| Query Tuning / Genetic Query Optimizer | `geqo`, `geqo_effort`, `geqo_generations`, `geqo_pool_size`, `geqo_seed`, `geqo_selection_bias`, `geqo_threshold` | the choice of a plan; every plan returns the same rows for a view whose value does not depend on the order the rows are read. One that does (an order-dependent aggregate: a float `sum`, `string_agg` or `array_agg` without `ORDER BY`) can change its value with the plan: a stated limit, section 7 row 22, reviewer P3-2, reproduced |
| Query Tuning / Other Planner Options | `constraint_exclusion`, `cursor_tuple_fraction`, `default_statistics_target`, `from_collapse_limit`, `join_collapse_limit`, `plan_cache_mode`, `recursive_worktable_factor` | the choice of a plan, as above |
| Query Tuning / Planner Cost Constants | `cpu_index_tuple_cost`, `cpu_operator_cost`, `cpu_tuple_cost`, `effective_cache_size`, `jit_above_cost`, `jit_inline_above_cost`, `jit_optimize_above_cost`, `min_parallel_index_scan_size`, `min_parallel_table_scan_size`, `parallel_setup_cost`, `parallel_tuple_cost`, `random_page_cost`, `seq_page_cost` | the choice of a plan, as above |
| Query Tuning / Planner Method Configuration | `enable_async_append`, `enable_bitmapscan`, `enable_distinct_reordering`, `enable_gathermerge`, `enable_group_by_reordering`, `enable_hashagg`, `enable_hashjoin`, `enable_incremental_sort`, `enable_indexonlyscan`, `enable_indexscan`, `enable_material`, `enable_memoize`, `enable_mergejoin`, `enable_nestloop`, `enable_parallel_append`, `enable_parallel_hash`, `enable_partition_pruning`, `enable_partitionwise_aggregate`, `enable_partitionwise_join`, `enable_presorted_aggregate`, `enable_self_join_elimination`, `enable_seqscan`, `enable_sort`, `enable_tidscan` | the choice of a plan, as above (row 22 of section 7; a view that reads `random()` or uses `LIMIT` without `ORDER BY` is outside this audit) |
| Replication / Sending Servers | `wal_sender_timeout` | a timeout of a walsender; not a query |
| Reporting and Logging / Process Title | `update_process_title` | the process title |
| Reporting and Logging / What to Log | `application_name`, `debug_pretty_print`, `debug_print_parse`, `debug_print_plan`, `debug_print_rewritten`, `log_connections`, `log_disconnections`, `log_duration`, `log_error_verbosity`, `log_lock_failures`, `log_lock_waits`, `log_parameter_max_length`, `log_parameter_max_length_on_error`, `log_replication_commands`, `log_statement`, `log_temp_files` | what the server writes to its log |
| Reporting and Logging / When to Log | `log_min_duration_sample`, `log_min_duration_statement`, `log_min_error_statement`, `log_min_messages`, `log_statement_sample_rate`, `log_transaction_sample_rate` | when the server writes to its log |
| Resource Usage / Disk | `file_copy_method`, `temp_file_limit` | limits on temporary files and the copy method of a file: an error at the limit, never a different value |
| Resource Usage / I/O | `backend_flush_after`, `effective_io_concurrency`, `io_combine_limit`, `maintenance_io_concurrency` | read-ahead and flush behaviour |
| Resource Usage / Memory | `hash_mem_multiplier`, `logical_decoding_work_mem`, `maintenance_work_mem`, `max_stack_depth`, `temp_buffers`, `vacuum_buffer_usage_limit`, `work_mem` | memory sizes: a query that needs more spills to disk or fails, with the same result |
| Resource Usage / Worker Processes | `max_parallel_maintenance_workers`, `max_parallel_workers`, `max_parallel_workers_per_gather`, `parallel_leader_participation` | the number of parallel workers; the same rows come back |
| Statistics / Cumulative Query and Index Statistics | `stats_fetch_consistency`, `track_activities`, `track_cost_delay_timing`, `track_counts`, `track_functions`, `track_io_timing`, `track_wal_io_timing` | what the server counts about its own activity |
| Statistics / Monitoring | `compute_query_id`, `log_executor_stats`, `log_parser_stats`, `log_planner_stats`, `log_statement_stats` | what the server counts or logs about its own activity |
| Vacuuming / Cost-Based Vacuum Delay | `vacuum_cost_delay`, `vacuum_cost_limit`, `vacuum_cost_page_dirty`, `vacuum_cost_page_hit`, `vacuum_cost_page_miss` | vacuum only |
| Vacuuming / Default Behavior | `vacuum_truncate` | vacuum only |
| Vacuuming / Freezing | `vacuum_failsafe_age`, `vacuum_freeze_min_age`, `vacuum_freeze_table_age`, `vacuum_max_eager_freeze_failure_rate`, `vacuum_multixact_failsafe_age`, `vacuum_multixact_freeze_min_age`, `vacuum_multixact_freeze_table_age` | vacuum only |
| Version and Platform Compatibility / Other Platforms and Clients | `transform_null_equals` | parse time only (`expr = NULL`), as above |
| Version and Platform Compatibility / Previous PostgreSQL Versions | `backslash_quote`, `escape_string_warning`, `standard_conforming_strings` | parse time only: a stored rule is already parsed and the engine passes every input as a parameter |
| Version and Platform Compatibility / Previous PostgreSQL Versions | `lo_compat_privileges` | large-object privileges |
| Version and Platform Compatibility / Previous PostgreSQL Versions | `synchronize_seqscans` | the order a scan returns rows; the counts do not depend on it and the examples are ordered by key |
| Write-Ahead Log / Settings | `commit_delay`, `commit_siblings`, `synchronous_commit`, `wal_compression`, `wal_init_zero`, `wal_recycle`, `wal_skip_threshold` | durability and write-ahead-log behaviour of a write; the run is read-only |
| Hidden from `diff_reader` | `session_preload_libraries`, `dynamic_library_path`, `extension_control_path`, `output_plugin_libraries` | superuser-only: the libraries a session loads, where the server looks for libraries and extension control files, and the logical-decoding plugins a slot may use; all need a file the operator installed (see above). Found by the first run of the host check, which reads them as the superuser |
| Hidden from every role (`NO_SHOW_ALL`) | `default_with_oids` | a stub kept for old clients: `on` is refused |
| Hidden from every role (`NO_SHOW_ALL`) | `role` | `SET ROLE`: changes the privileges of a run, which can end it with a permission error and never gives it a different value (`row_security` is off, so no policy filters) |
| Hidden from every role (`NO_SHOW_ALL`) | `seed` | the seed of `random()`; a view that calls `random()` is refused |
| Hidden from every role (`NO_SHOW_ALL`) | `ssl_renegotiation_limit` | accepted for old clients and range-limited to 0..0: a no-op (M3 review, P3-A) |
| Hidden from every role (`NO_SHOW_ALL`) | `session_authorization` | `SET SESSION AUTHORIZATION`, as `role`; a non-superuser cannot use it |

## Not done, on purpose (v0.1.1; added to the list of decision 0008)

- The unforced race test (`tests/test_trust.py::test_the_unforced_race_...`) asserts no split of its outcomes; the forced tests carry
  the property (reviewer P3-2).
- `:opfamilies` of a `ROWCOMPAREEXPR` are allowed but not judged (see the reasons table): require every oid to be in `pg_catalog`.
- A behavioural test for `gin_fuzzy_search_limit` (only the pin is tested).
- v0.1.1, from the round-7 delta check (all reproduced or reasoned there, none gives a wrong verdict except where said):
  - refuse in a view the aggregates whose value depends on the order of the rows (those without `:aggorder`, and float `sum`/`avg`): section 7 row 22;
  - P3-3: connect with `client_encoding=UTF8` (a `SQL_ASCII` or `LATIN1` role default gives a false `missing_column` or a `database_error`, exit 3);
  - P3-4: read `zero_damaged_pages` and `ignore_checksum_failure` at the start of a run and refuse when either is on;
  - P3-5 (infrastructure): `make build` retags the shared `dc-table-diff-verifier-*:local` images and the preflight does not guard builds, so a build
    in one clone fails another runner's `make ci` with `stale_image_tree` (this is what failed the first round-7 `make ci`): tag the images per run
    project, or take the exclusive lock in `scripts/build_images.sh`;
  - P3-A: enumerate the `NO_SHOW_ALL` settings mechanically in `tests/infra/test_settings_universe.sh` (take every identifier-like string of the
    server binary, pass each to `pg_settings_get_flags`, skip aliases such as `sort_mem`, `vacuum_mem` and `ssl_ecdh_curve`, and require
    `NO_SHOW_ALL` and settable to equal the named list), instead of a list written by hand;
  - tighten the `partition_mismatch` explanation: require the change the validation finds to be in a member's child list (a genuine counting fault
    that coincides with an unrelated change of the closure is reported as `relation_changed` today).
- A finer class than `type`, a connect timeout on the validation connection, and the `password=` caller (decision 0008).
- Locking a composite's relation where it is a table (it would prevent the change instead of detecting it); needs the table in the
  closure.

## Found by the closing run (round 6), fixed in round 7

The closing run of round 6 failed once: `test_the_unforced_race_never_reports_identical_and_complete_for_relations_that_differ_in_every_committed_state`
raised `EngineError: engine: partition_mismatch` out of `compare.compare` (one failure in the closing run's single execution
of the test; it had passed in the 20 repeat runs, the whole-suite run and the earlier fresh-clone run, so the rate is low and unmeasured).
Nothing in round 6 touches that path. The cause, shown by a probe and by a forced test: `ALTER TABLE ... ATTACH PARTITION` takes only
`SHARE UPDATE EXCLUSIVE` on the parent, which does not conflict with the engine's `ACCESS SHARE`, and it is not MVCC-safe: a query of
the parent inside an open `REPEATABLE READ` snapshot sees the attached partition's rows (the probe read 2 rows, then 3 after the
attach committed). When that lands between the totals statements and the counts statement, the counts do not add up to the totals
and the structural guard in `read_counts` stops the run.

Round 6 left it as an error (exit 3) and recorded the better mapping for v0.1.1. The round-6 delta check (P2-1) pointed out that this
contradicts section 4 and section 7 row 3 of `docs/comparison-rules.md`, which promise `relation_changed` (exit 2) for a change the
locks cannot prevent, and that on a large table the window is the whole run time of both totals scans. **Round 7 fixes it in the
engine:** on `partition_mismatch`, `execute` runs `session.validate(relations)`. If it finds a change (the attached partition is a
lock the run holds that no recorded closure lists, and the children list is fingerprinted) it raises `Changed` and the record is
`relation_changed`, incomplete, exit 2. If it finds nothing, the mismatch is no change of the relations but a fault of the engine's own
counting, and the `EngineError` stands (exit 3). The guard stays what it was for every other cause. Tests:
`test_a_partition_attached_between_the_totals_and_the_counts_is_relation_changed_exit_2` (forced) and
`test_a_mismatch_that_no_change_of_the_relations_explains_is_still_an_engine_error_exit_3` (forced, a total made wrong with no DDL);
the unforced race test no longer accepts any error. Controls: `partition-mismatch-not-validated` and `partition-mismatch-always-a-change`.
