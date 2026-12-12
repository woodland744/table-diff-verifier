# Comparison rules

What "the same" means for this tool, written before any expectation, replay or engine, from the PostgreSQL documentation
(version 18) and the plan (R3, R6 to R9, R12, KTD5, KTD7), not from what any code does. The rules are checked against
PostgreSQL itself in `tests/test_rules_semantics.py`, so this table is not the only witness of its own claims.

References are to the PostgreSQL manual: "Data Types" (chapter 8), "Functions and Operators" section 9.2 (comparison),
"Concurrency Control" 13.2 (transaction isolation), "Localization" 23.2 (collation support), and the reference pages
CREATE COLLATION, BEGIN and SET TRANSACTION.

## 1. Rows and keys

The key is declared, never inferred (R2). For one relation (a side) the rows divide as follows, and **every row falls in
exactly one class**:

| Class | Which rows |
|---|---|
| null-key | a row with NULL in any key column (R3) |
| duplicate | a row whose key (all key columns non-NULL) occurs on more than one row of this side |
| withheld by the other side | a row whose key occurs once on this side, but is a duplicate on the other side |
| only this side | a row whose key occurs once on this side and not at all on the other |
| paired | a row whose key occurs once on this side and once on the other |

Key equality is the equality of section 2 for the key column's type, with text-family keys compared byte-exact
(section 2, text). A row in the first three classes is never value-compared and never merged with another (R3): it is
counted, listed, and makes the result incomplete (`null_key`, `duplicate_key`). A key that is a duplicate on one side is
withheld from pairing on **both** sides, so the other side's single row is neither "only before" nor "only after" nor
paired: it is withheld (the key is not known to mean one row).

Per side, `rows = null-key + duplicate + withheld by the other side + only this side + paired`; and
`paired(before) = paired(after)`. The engine asserts this identity in every run.

A set of rows with the same key is one **key**; "keys" below counts distinct keys, "rows" counts rows.

## 2. Equality per type (R7)

Values of a column present on both sides with the same supported type are compared exactly. NULL equals NULL and NULL never
equals a value: the comparison is `IS NOT DISTINCT FROM` (section 9.2, "Comparison Functions and Operators"), which treats two
NULLs as the same and a NULL and a value as different, where plain `=` would yield NULL. The empty string is not NULL
(PostgreSQL, unlike Oracle, keeps them apart).

| Type family | Types | Two values are equal when | Notes and traps |
|---|---|---|---|
| integer | `int2`, `int4`, `int8` | they are the same integer | |
| numeric | `numeric` | they are the same number (8.1.2, "Arbitrary Precision Numbers") | `1.0`, `1.00` and `1` are equal; the scale is a display property. `numeric` also holds `NaN` (equal to itself) |
| float | `float4`, `float8` | they are the same IEEE value, with `NaN` equal to `NaN` (8.1.3, "Floating-Point Types": "PostgreSQL treats NaN values as equal") | `-0` and `0` are equal under `=` in PostgreSQL; `Infinity` equals `Infinity`; no tolerance, ever (R7) |
| text | `text`, `varchar(n)` | their bytes are equal, **whatever the column's collation** | Trailing spaces are significant. A nondeterministic collation (23.2.2.4, "Nondeterministic Collations") can declare `'A'` and `'a'`, or two canonically equivalent Unicode spellings, equal; this tool compares with the `"C"` collation, which compares bytes, so they differ. No trimming, no case folding, no Unicode normalisation |
| bpchar | `char(n)` | they are equal after PostgreSQL's padding rule (8.3, "Character Types": trailing spaces are semantically insignificant in a comparison of two `character` values) | `'a'` and `'a  '` in a `char(3)` are the same value; compared under `"C"` too |
| boolean | `bool` | both true or both false | |
| date | `date` | the same calendar date | |
| time | `time` (without time zone) | the same time of day | `timetz` is not supported (below) |
| timestamp | `timestamp` (without time zone) | the same date and time as written (8.5.1.3, "Time Stamps") | an offset in an input literal is ignored by PostgreSQL, so none is meaningful here |
| timestamptz | `timestamptz` | they are the same instant (8.5.1.3: stored in UTC; the session zone only affects display) | one instant written in two zones is one value |
| uuid | `uuid` | the same 128 bits (8.12, "UUID Type") | the input case of the hex digits is not part of the value |
| bytea | `bytea` | the same bytes (8.4, "Binary Data Types") | |

## 3. Columns (R5, R6, R8)

Columns are matched by name. Every column of either relation ends in **exactly one** of these classes (value treatment):

| Class | Which columns |
|---|---|
| key | the declared key columns |
| excluded | named by `exclude` (R5): not value-compared, listed, never makes the result incomplete |
| one side | present on one side only: a schema difference (added or removed), nothing to value-compare |
| not compared | present on both sides but not compared, with a reason (below) |
| compared | present on both sides, supported, and compared as below |

Precedence: key, then excluded, then one side, then not compared, then compared. A column on one side only is a schema
difference even when it is excluded (exclusion is "from value comparison"). A **retyped** column (its type, with modifier,
as `format_type` prints it, differs between the sides) is a schema difference in addition to its value treatment. Column
order is reported (`order_changed`: the relative order of the columns present on both sides differs) and is **not** a
difference.

A column is **not compared** (making the result incomplete, R12) when:

- `unsupported_type`: either side's type is outside the allowlist of section 2 (`json`, `jsonb`, `interval`, `timetz`,
  `money`, arrays, ranges and multiranges, geometric types, network types, bit strings, `xml`, enums, domains, composites,
  and every other type). `json` has no equality operator at all; the others have operators this tool refuses to rely on
  (`jsonb` equality, for one, ignores key order and whitespace and so decides what "the same document" means);
- `incomparable_retype`: the types differ and are not both in {`int2`, `int4`, `int8`, `numeric`} (compared as `numeric`) or
  both in {`text`, `varchar`}. So `int4` to `int8`, `numeric(10,2)` to `numeric(12,4)`, `int4` to `numeric` and
  `varchar(10)` to `text` are compared; `timestamp` to `timestamptz`, `text` to `int4`, `char(3)` to `text`, `char(3)` to
  `char(5)`, `float4` to `float8` and `float8` to `numeric` are not (no "close enough" mapping, R8).

A key column must exist on both sides with a supported type (otherwise the run is an input error); a retyped key is accepted
only within the two comparable classes. An excluded column must exist on at least one side and must not be a key column (the key is what pairs the rows).

## 4. Outcome (R11, R12)

Differences are: any schema difference (added, removed or retyped column), any key only before or only after, any changed
value in a compared column. "Not compared" items are: duplicate keys (per side), null keys (per side), each unsupported or
incomparable column, and a time-out.

- **different** (exit 1): at least one difference. `complete` is false if anything was not compared.
- **incomplete** (exit 2): no difference found, and something was not compared.
- **identical** (exit 0): no difference and nothing not compared.
- A run that stops at its time limit reports what it could not finish as not compared (`timed_out`, with `complete` false).
  Counts that were not fully computed are not given: before the counting statement has finished, `rows`, `changed` and
  `examples` are absent. Once it has finished its counts are exact and are kept, and only what was not obtained (the examples)
  is absent. A difference that is known outranks the time-out: a schema difference, or counts that show only-before,
  only-after or changed rows, give **different** (exit 1) with `complete` false; with no difference known the outcome is
  **incomplete** (exit 2). A run is cut off before its schema is known (the lock on a relation was not obtained in time) is
  **incomplete** with no schema either.
- A relation that changed under the run in a way the locks cannot prevent (section 7, `relation_changed`) is handled like a
  time-out that discarded the counts: its reason is listed, nothing it read is reported, and a schema difference still counts.
- A relation whose read depends on something the tool cannot see through (section 7, `opaque_dependency`, with the side and a
  class: `function`, `operator`, `volatile_function`, `reading_function`, `relkind_<k>`) is not read at all: the reason is
  listed per side and class, no count is given, and a schema difference still counts.

"Identical" and every difference are reported only for what was compared.

## 5. Counts (R9)

Per run, exact: the rows of each side; per side the null-key rows, duplicate keys and rows, and rows withheld by the other
side; paired, only-before and only-after rows; paired rows with no changed compared column (unchanged), and with at least
one (changed rows); and per compared column the number of paired rows whose value changed. A paired row is counted once in
"changed rows" however many columns changed.

## 6. Examples

Per kind (only before, only after, duplicate keys per side, null-key rows per side, changed values per column), the key
values of the first rows in key order, up to the cap (default 20; 0 gives none). Key order is by key column, in the order
declared, with text under `"C"` and NULLs last. Keys are rendered as PostgreSQL's text output under UTC, ISO dates,
`extra_float_digits = 1` and hex `bytea` (R14). Values of non-key columns are given only when asked for.

## 7. The snapshot and the read closure: every way a read can differ from what a relation holds (R4, R13)

Both relations are read in one `REPEATABLE READ`, `READ ONLY` transaction (13.2.2: every statement sees the snapshot of the
first, so rows committed meanwhile are invisible), under settings the tool sets itself (UTC, ISO, `extra_float_digits = 1`, hex
`bytea`, `row_security = off`, `search_path = pg_catalog, pg_temp`), never the role's defaults. The deadline is for the whole run;
each statement is given the time that remains.

A snapshot alone is not enough. `TRUNCATE` and the table-rewriting forms of `ALTER TABLE` are **not MVCC-safe** (13.6, "Caveats"):
a snapshot taken before they commit reads the new file as if it were the old state. `ALTER TABLE ... ATTACH PARTITION` and
`... INHERIT` take only `SHARE UPDATE EXCLUSIVE` on the parent, which does not conflict with the shared lock the engine holds, so
a child can appear under a parent the engine is reading. And what a *view* reads is not what its own name says. The general
point: *what `diff_reader` reads is not always what the relation holds, and the engine could not tell.* One rule closes the class
(decision 0007):

1. **The read closure.** In the snapshot, for each side: the relation; for a view, every relation its rewrite rule reads,
   recursively; for every table in the set, its `pg_inherits` children (partitions and inheritance), recursively; a materialized
   view is a leaf (its stored rows are what is read). Each member is fingerprinted: oid, schema and name, kind, `relfilenode`, a
   hash of the stored rule, and the set of its children.
2. **Opaque dependencies: known-good lists.** The run is **incomplete** (`opaque_dependency`, with the side and a class) unless
   everything the closure reaches is known to be transparent.
   - *Functions* (every function, aggregate, window function and operator's function a view's stored rule reaches): transparent
     only if it is in `pg_catalog` and immutable, or one of ten audited stable functions whose value is fixed for the
     transaction under the settings the engine pins and the transaction's start time (`now()`, `transaction_timestamp()`,
     `date(timestamptz)`, `date_trunc(text, timestamptz)`, `date_part(text, timestamptz)`, `extract(text, timestamptz)`,
     `timestamp(timestamptz)`, `timestamptz(date)`, `timestamptz(timestamp)`, `time(timestamptz)`; decision 0007 item 3).
     Everything else is opaque: a function outside `pg_catalog` (`function`), a stable one that reads the live catalog or
     statistics (`stable_function`: `to_regclass`, `has_table_privilege`, `current_setting`, `pg_stat_get_*`, and also `concat`,
     `to_char`, `format`, which are stable and not on the list), a volatile one (`volatile_function`), and an operator outside
     `pg_catalog` (`operator`).
   - *Types* (decision 0008): every type the stored rule names is resolved, `:vartype` included: through a domain to its base type,
     through an array to its element, through a range to its subtype and through a composite to its attributes' types. A type
     is transparent only if it is a domain, composite or array (a container: its parts are judged on their own) or a `pg_catalog`
     type whose input and output functions are each immutable or on a short audited list (the date and time family and the
     container I/O functions). Everything else is opaque: a `reg*` type, matched by oid (`reg_type`), and any other type whose text
     form or constructor may read the catalog or the session (`type`): an enum, a user base type, a range over a user type, `money`,
     `aclitem`, `xml`, the polymorphic pseudo-types. A view can turn a value of such a type into compared text by an I/O coercion
     (`e::text`), and the output function then reads the live catalog, not the snapshot; a view that merely passes such a column
     through is refused too, because the stored rule does not say which of the two it does. A table is not a view: its columns are
     read as stored, and a column of such a type is not compared (`unsupported_type`).
   - *Composites* (decision 0009): a composite type's shape is read live (`record_out` uses the current definition) and nothing
     can lock it, so every composite the rules reach (a user composite, a table's rowtype, nested ones) is fingerprinted with
     its `pg_attribute` rows, dropped ones and `xmin` included, and validated under the locks: a change in the window,
     including one made and undone, is `relation_changed`.
   - *Node kinds* (decision 0009): the stored rule is read through a list of what is known. Every node tag and field name in it
     must be on the audited lists for PostgreSQL 18.6, or the rule is `unparsed_rule`: the SQL/JSON functions (`JSON_VALUE`,
     `JSON_QUERY`, `JSON_EXISTS`, `IS JSON`, `JSON_TABLE`, the constructors), XML constructors, `TABLESAMPLE`, `GROUPING()`,
     `FOR UPDATE/SHARE` and anything a later release adds are refused until audited. Ordinary SQL is unchanged.
   - *Relations*: a member is readable only if it is a plain table, a partitioned table, a view or a materialized view outside
     `pg_catalog`, `information_schema` and every `pg_*` schema (`system_relation`, `relkind_<k>`); the relations a rule names are
     checked as well as the ones `pg_depend` lists, because `pg_depend` has no entry for a pinned object such as `pg_class`.
   - *Shape*: the function and operator oids are read from the stored rule text; a rule whose text does not have the shape the
     scan assumes (the count of each function-bearing node kind differs from the count of its field, or a field that names a
     function or operator is not one the scan knows) is opaque (`unparsed_rule`): `TABLESAMPLE`, a `RANGE` frame with an offset.
   Ordinary builtins, casts, aggregates, window functions, joins and the transaction-time family stay complete. Default
   expressions, stored generated columns, triggers and constraints do not affect the stored values a read returns and are not
   part of the closure. (On PostgreSQL 18 a *virtual* generated column, the default, is computed on read; it is still safe here:
   its expression must be immutable and built from the row's own columns and builtins, and `ALTER ... SET EXPRESSION` takes
   `ACCESS EXCLUSIVE`, so it cannot change while the engine holds its lock.)
3. **Lock what can be locked.** `LOCK TABLE ... IN ACCESS SHARE MODE` on both relations before the statement that takes the
   snapshot. It reaches views' base relations and children. The engine then **reads `pg_locks`** and requires an
   `AccessShareLock` of its own on every member that can be locked; a member that is missing is locked by name and checked
   again, and one that still is not makes the run `relation_changed`. A materialized view cannot be locked by `LOCK` (42809); it
   is locked by a `SELECT ... LIMIT 0` by name, and `pg_locks` shows whether the lock landed on the relation that was
   fingerprinted: a name renamed to another relation since the snapshot locks that other one, and the run is `relation_changed`.
4. **Bind by identity.** The data statements name the two relations by name. That is sufficient because, once the locks are
   held and verified by oid, a rename of a held relation waits for the run; for a materialized view the verification above is
   the identity proof. Views reach their members by oid through the rule.
5. **Validate before the locks are released.** After the last data statement and still inside the transaction, from a second
   session (a statement of its own, a fresh snapshot of the committed catalog), the two names are resolved again, the closure of
   each recorded oid is recomputed and compared whole (oid, name, kind, file, rule hash, child set, columns), and this
   backend's own locks are listed: a relation it locked that no recorded closure holds was read by a data statement, which is
   how a child attached after the snapshot shows (indexes, toast tables and the system catalogs the engine's own queries touch
   are not data). Any difference is `relation_changed`: incomplete, nothing it read is reported. Because the validation runs
   while the locks are held, `DETACH`, `NO INHERIT`, `DROP`, a rename or a rewrite of a locked member cannot commit before it,
   so a change cannot be made and undone around it.
6. **Why this covers every path.** A read of a member differs from the state at the snapshot only if (a) rows changed: ordinary
   `INSERT`/`UPDATE`/`DELETE` is MVCC-safe and the snapshot handles it; (b) its file changed (`TRUNCATE`, rewrite, refresh):
   needs `ACCESS EXCLUSIVE`, which waits for a held lock, and for the one member that cannot be locked until it is locked the
   fingerprint differs (a new file number is never an old one, so it cannot be changed back); (c) its definition, name, identity or child set changed: renames, `CREATE OR REPLACE VIEW`, drop and
   recreation need `ACCESS EXCLUSIVE` too, `ATTACH`/`INHERIT` do not, and the child set is in the fingerprint; (d) the read goes
   through something the closure does not contain: opaque, so the run is incomplete; or (e) the role sees a subset: row
   security (an error) and privileges (an error). A change committed before the snapshot is simply the state read. Every path is
   prevented, detected or opaque; what is left is stated below, and none of it can give *identical and complete* for relations
   that differ.

A **view** is compared as *what the view returns to `diff_reader`*: its definition, its owner's rights and any filtering in it are
part of its meaning.

Status per way a read can be narrowed or shifted. A row names the tests that prove it as `tests/<file>.py::<test>`;
`tests/test_rules_section7.py` pins every row's classification, requires every named test to exist, and requires every row that
claims a check (prevented, detected, incomplete) to name one.

| # | The read is narrowed or shifted by | Status, how, and the tests |
|---|---|---|
| 1 | `TRUNCATE`, a table rewrite, a rename, a drop and recreation, a view redefinition, `DETACH` or `NO INHERIT` on a member of the closure that can be locked | **prevented**: the member is locked before the snapshot and `pg_locks` proves it; the statement waits for the run. `tests/test_consistency.py::test_a_truncate_and_reload_that_commits_while_the_engine_waits_is_seen_as_the_state_it_made`, `tests/test_consistency.py::test_a_column_rename_that_commits_while_the_engine_waits_is_seen_whole_not_half_seen`, `tests/test_consistency.py::test_a_relation_dropped_and_recreated_while_the_engine_waits_is_the_new_relation_whole`, `tests/test_consistency.py::test_a_view_is_protected_through_its_base_tables`, `tests/test_consistency.py::test_a_partitioned_table_and_an_inheritance_parent_are_locked_with_their_children`, `tests/test_closure.py::test_every_member_of_the_closure_is_locked_when_the_data_statements_start`, `tests/test_closure.py::test_ddl_that_could_change_what_the_engine_reads_waits_until_the_engine_is_done` |
| 2 | a lock that cannot be had in time, or a deadlock on the locks | **detected**: `lock_timeout` is what remains of the run's deadline; the result is `incomplete`, `timed_out`, never an error and never identical. `tests/test_consistency.py::test_a_lock_that_is_not_released_before_the_deadline_is_a_time_out_not_an_error_and_never_identical` (the deadlock mapping is in code, not exercised) |
| 3 | `ATTACH PARTITION` or `INHERIT` committed after the snapshot (`SHARE UPDATE EXCLUSIVE` on the parent, the new child unlocked), at any depth, under a view too | **detected**: the child set and the members' columns are in the fingerprint and a child the engine read is in its own locks; `relation_changed`; an attach that lands between the totals statements and the counts statement makes the counts disagree with the totals (the parent is read in an open snapshot but is not MVCC-safe), the engine's structural guard fires and the validation under the locks explains it: `relation_changed`, exit 2, and only a mismatch that no change explains stays `engine: partition_mismatch`, exit 3 (decision 0009). `tests/test_trust.py::test_a_partition_attached_between_the_totals_and_the_counts_is_relation_changed_exit_2`, `tests/test_trust.py::test_a_mismatch_that_no_change_of_the_relations_explains_is_still_an_engine_error_exit_3`, `tests/test_closure.py::test_a_partition_attached_after_the_snapshot_is_detected_not_read_as_a_mixed_state`, `tests/test_closure.py::test_an_inheritance_child_added_after_the_snapshot_is_detected`, `tests/test_closure.py::test_a_partition_of_a_partition_attached_after_the_snapshot_is_detected`, `tests/test_closure.py::test_a_view_over_a_partitioned_table_sees_a_partition_attached_after_the_snapshot`, `tests/test_closure.py::test_the_fingerprint_of_the_closure_changes_with_each_kind_of_change`, `tests/test_closure.py::test_validation_compares_the_names_again_and_the_whole_closure`, `tests/test_trust.py::test_the_fingerprint_includes_the_columns_so_a_rename_swap_on_a_materialized_view_changes_it` |
| 4 | a **materialized view**, which `LOCK` refuses (42809) and a view's lock does not reach: refreshed, renamed away with another relation renamed into its name, dropped and recreated | **prevented** once locked by name with its identity read back from `pg_locks`; **detected** for what happened before that, by the fingerprint (`relfilenode`, oid, name). `tests/test_consistency.py::test_a_materialized_view_refreshed_during_the_run_is_detected_and_nothing_is_reported_as_final`, `tests/test_consistency.py::test_a_materialized_view_dropped_and_recreated_during_the_run_is_detected`, `tests/test_closure.py::test_a_materialized_view_renamed_away_and_another_relation_renamed_into_its_name_is_detected`, `tests/test_closure.py::test_a_view_over_a_materialized_view_that_is_swapped_the_same_way_is_detected` |
| 5 | a materialized view that is not refreshed | **stated limit**: it is compared as it is stored; its source tables are not read. `tests/test_consistency.py::test_a_materialized_view_nobody_touches_is_compared_normally_and_its_staleness_is_what_it_stores` |
| 6 | **row-level security**: rows filtered by a policy, or all rows when it is enabled with no policy | **prevented**: `row_security = off` makes PostgreSQL raise 42501 instead of filtering (tables, `FORCE`, `security_invoker` views); the engine tells it from a missing privilege by `relrowsecurity` in the catalog, not by the message. `tests/test_consistency.py::test_row_level_security_with_no_policy_is_refused_not_read_as_an_empty_table`, `tests/test_consistency.py::test_a_select_policy_that_hides_rows_is_refused_not_read_as_a_smaller_table`, `tests/test_consistency.py::test_forced_row_level_security_is_refused_too`, `tests/test_consistency.py::test_a_security_invoker_view_over_a_table_with_row_level_security_is_refused`, `tests/test_consistency.py::test_a_partition_with_its_own_policy_is_not_filtered_through_its_parent`, `tests/test_closure.py::test_row_security_is_recognised_from_the_catalog` |
| 7 | **column privileges** | **detected**: a column the role may not select is an error, `permission_denied`, not an absent column. `tests/test_consistency.py::test_a_missing_column_privilege_is_a_permission_error_naming_nothing` |
| 8 | **security barrier and invoker views**, views that filter, `SELECT` rules | **stated limit**: a view is compared as what it returns to `diff_reader`; what it hides is part of its meaning, so two views that return the same rows are the same relation to this tool |
| 9 | a view that reaches anything not known to be transparent: a function outside `pg_catalog`, a stable or volatile builtin not on the audited list (live catalog, statistics, settings), a type that is not known to be transparent anywhere in the rule (a `reg*` type, an enum or other user type, `money`, `aclitem`, also inside a domain, array, range or composite), a system or foreign relation, a rule the scan cannot parse | **incomplete**: `opaque_dependency` per side and class, nothing is read. `tests/test_trust.py::test_a_view_that_reaches_anything_not_known_to_be_transparent_is_incomplete`, `tests/test_trust.py::test_the_reviewers_live_catalog_input_is_incomplete_not_identical`, `tests/test_trust.py::test_ordinary_views_with_builtins_stay_complete`, `tests/test_trust.py::test_the_non_immutable_functions_the_tool_trusts_exist_with_the_volatility_the_audit_recorded`, `tests/test_trust.py::test_the_rule_text_the_scan_reads_has_the_shape_the_scan_assumes`, `tests/test_closure.py::test_views_over_functions_that_read_tables_are_incomplete_and_never_identical_after_a_truncate`, `tests/test_closure.py::test_a_volatile_builtin_in_a_view_is_opaque_and_a_view_with_ordinary_builtins_is_not`, `tests/test_closure.py::test_ordinary_relations_stay_complete`, `tests/test_types.py::test_an_enum_shown_as_text_by_a_view_is_opaque_and_a_label_rename_in_the_window_cannot_give_identical`, `tests/test_types.py::test_a_regclass_array_shown_as_text_by_a_view_is_opaque_and_renames_in_the_window_cannot_give_identical`, `tests/test_types.py::test_a_type_that_hides_an_opaque_type_in_a_container_is_opaque`, `tests/test_types.py::test_a_plain_column_of_a_domain_over_a_builtin_type_is_not_opaque`, `tests/test_types.py::test_a_view_that_passes_an_enum_column_through_is_opaque_the_cost_of_failing_closed`, `tests/test_types.py::test_a_table_with_an_enum_column_is_not_a_view_and_is_still_complete`, `tests/test_types.py::test_builtin_types_whose_input_and_output_do_not_read_the_catalog_stay_transparent`, `tests/test_types.py::test_the_pg_catalog_types_that_are_not_transparent_are_the_ones_audited` |
| 10 | **foreign tables** | **refused by construction**: as an input the kind is not read (`relation_not_found`); under a view it is an opaque `relkind_f` member. Not exercised: creating one needs a foreign data wrapper and `CREATE EXTENSION`, which `fixture_loader` may not do |
| 11 | **temporary tables and a shadowing `search_path`** | **prevented**: relations are always schema-qualified from the catalog and the engine's own operators resolve through `pg_catalog, pg_temp`; `diff_reader` has no `TEMPORARY` privilege. `tests/test_consistency.py::test_an_operator_in_the_roles_search_path_cannot_redefine_equality` |
| 12 | rows inserted, updated or deleted by other sessions during the run | **prevented**: the snapshot. `tests/test_compare.py::test_rows_committed_by_another_session_between_the_engines_statements_are_not_seen` |
| 13 | `REFRESH MATERIALIZED VIEW CONCURRENTLY` | **reasoned**: it changes the rows with ordinary MVCC-safe DML and keeps the file, so the snapshot reads the old contents whole. Not exercised: it needs `TEMPORARY`, which `fixture_loader` does not have |
| 14 | column defaults, stored generated columns, triggers, constraints, policies of a table in the closure; virtual generated columns (PostgreSQL 18) | **reasoned**: they act on writes (or on a read only through row security, row 6); a stored value is read as stored; a virtual generated column is computed on read from immutable builtins over the row, and changing its expression needs `ACCESS EXCLUSIVE`, which the engine's lock excludes |
| 15 | the run's own shared lock delaying someone else's DDL | **stated limit**: the lock lasts as long as the run, which the deadline bounds; a change committed after the validation is after the run |
| 16 | a change made and undone around the run (an `ATTACH` in the window and a `DETACH` queued behind the engine, `INHERIT` and `NO INHERIT`) | **prevented**: the validation runs before the locks are released, and a queued `DETACH`/`NO INHERIT` needs a lock the engine holds; the child the engine read is seen in its own locks. `tests/test_trust.py::test_an_attach_in_the_window_and_a_detach_queued_behind_the_engine_cannot_restore_the_recorded_state`, `tests/test_trust.py::test_an_inherit_in_the_window_and_a_no_inherit_queued_behind_the_engine_cannot_restore_the_recorded_state`, `tests/test_trust.py::test_the_unforced_race_never_reports_identical_and_complete_for_relations_that_differ_in_every_committed_state`, `tests/test_trust.py::test_a_table_with_an_index_and_large_values_is_complete_the_locks_on_indexes_and_toast_are_not_foreign` |
| 17 | a member of the closure the role cannot lock (an owner's view over a materialized view the role may not select) | **incomplete**: `opaque_dependency`, class `not_lockable`, because the engine cannot guarantee its state. `tests/test_trust.py::test_a_materialized_view_the_role_cannot_select_is_not_lockable_and_the_run_is_incomplete_not_an_error`; when the unselectable materialized view is an input itself the run is an error in the input, `permission_denied`, as it is for a table: `tests/test_types.py::test_a_materialized_view_input_the_role_cannot_select_is_a_permission_error_like_a_table`, `tests/test_types.py::test_a_view_over_a_materialized_view_the_role_cannot_select_stays_not_lockable` |
| 18 | the validation's own check of the locks passing for want of anything to check (a wrong or empty backend pid behind a pooler, another server) | **prevented**: the pid is read inside the transaction, and the locks listed must include every recorded member that can be locked; an empty or wrong list is `relation_changed`. `tests/test_types.py::test_validation_that_finds_none_of_the_engines_locks_fails_closed`, `tests/test_types.py::test_the_locks_listed_for_a_backend_must_include_every_recorded_member` |
| 19 | a composite type's shape changed under the run (`ADD`/`DROP ATTRIBUTE` on a type, `ALTER TABLE ... ADD COLUMN` on a table whose rowtype is a column type), also made and undone | **detected**: the closure holds every reached composite with a fingerprint of its attributes (dropped ones and `xmin` included) and the validation under the locks compares it; `relation_changed`. `tests/test_shapes.py::test_an_attribute_added_to_a_composite_in_the_window_is_detected_and_the_final_state_differs`, `tests/test_shapes.py::test_an_attribute_added_and_dropped_again_in_the_window_is_detected_the_dropped_row_remains`, `tests/test_shapes.py::test_an_attribute_renamed_and_renamed_back_in_the_window_is_detected_a_change_that_leaves_the_same_text_is_still_a_change`, `tests/test_shapes.py::test_the_rowtype_of_a_table_used_as_a_column_type_is_covered_too_though_the_table_is_not_in_the_closure`, `tests/test_shapes.py::test_a_nested_composite_is_covered`, `tests/test_shapes.py::test_the_closure_lists_every_reached_composite_with_a_fingerprint_that_changes_with_each_kind_of_change` |
| 20 | a node kind or field of a stored rule that the engine has not audited (`JSON_VALUE ... RETURNING enum`, a new PostgreSQL node) | **incomplete**: `opaque_dependency`, class `unparsed_rule`, nothing is read. `tests/test_nodes.py::test_json_value_returning_an_enum_is_refused_and_a_label_rename_in_the_window_cannot_give_identical`, `tests/test_nodes.py::test_json_value_returning_a_regclass_is_refused_and_renames_in_the_window_cannot_give_identical`, `tests/test_nodes.py::test_a_construct_whose_node_kind_is_not_on_the_list_is_refused`, `tests/test_nodes.py::test_ordinary_sql_still_reads_as_complete`, `tests/test_nodes.py::test_a_closure_read_with_a_narrower_list_of_tags_or_fields_is_unparsed_and_the_audited_lists_are_not`, `tests/test_nodes.py::test_every_node_tag_and_field_the_server_emits_in_the_catalog_and_the_corpus_is_allowed_or_explicitly_refused` |
| 21 | the examples statement cancelled by the server (the transaction aborts and its locks go) | **prevented**: the examples run in a savepoint, and an error inside it aborts only the subtransaction, so the run's own locks and snapshot survive and the validation still runs and the counts survive. `tests/test_shapes.py::test_examples_cancelled_by_the_server_keep_the_counts_that_prove_a_difference` |
| 22 | a view whose value depends on the order its rows are read (`sum` or `avg` of floating-point values, `string_agg` or `array_agg` without `ORDER BY`), read under a different plan: the planner settings of the role or database, a fresh `ANALYZE`, parallel query | **stated limit**: the engine pins no planner setting (they choose a plan and every plan returns the same rows), but a value that depends on row order can change with the plan; the same view can be `identical` by default and `different` with `enable_seqscan = off`. The view is compared as what it returned in this run. `tests/test_shapes.py::test_an_order_dependent_aggregate_in_a_view_can_change_with_the_plan_the_stated_limit_of_section_7_row_22` shows the limit so the statement stays true (reviewer P3-2). Refusing these aggregates in a view is on the v0.1.1 list of decision 0009 |

The relations are locked one after the other, in the order given; a deadlock with a session that locks them in the opposite
order is broken by PostgreSQL and is reported as a time-out.
