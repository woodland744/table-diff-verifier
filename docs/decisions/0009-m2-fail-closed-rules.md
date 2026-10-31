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
2. **What the allowlist refuses that worked before** (each was complete in round 5; the red log shows `json_value`, `json_query`,
   `json_exists`, `is json predicate` and `xmlelement` complete there): the SQL/JSON functions `JSON_VALUE`, `JSON_QUERY`,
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
| `SUBSCRIPTINGREF` | array subscripting: the container and element types are roots and judged; the handler is `array_subscript_handler`, immutable |
| `RELABELTYPE` | a binary-compatible relabelling: no code runs |
| `COERCEVIAIO` | text input and output of the types: every type it names is a root, judged, and the input functions' settings are pinned |
| `ARRAYCOERCEEXPR` | an element-wise coercion: its element expression is part of the rule |
| `COLLATEEXPR` | names a collation by oid: a collation's behaviour does not change while an object depends on it |
| `CASEEXPR` | evaluates its arguments |
| `CASEWHEN` | one branch of a `CASE` |
| `CASETESTEXPR` | the value being tested by a simple `CASE` |
| `ARRAYEXPR` | builds an array: the element type is a root |
| `ROWEXPR` | builds a row: the row type is a root (`record` is an audited container; a named composite is fingerprinted) |
| `ROWCOMPAREEXPR` | row comparison: its operators (`opnos`) are judged; the operator families are only used to pick them at parse time |
| `COALESCEEXPR` | evaluates its arguments |
| `MINMAXEXPR` | `GREATEST`/`LEAST`: compares with the type's default operator class, so every argument type is judged (a user type is opaque) |
| `SQLVALUEFUNCTION` | `current_date`, `current_user`, `current_schema`, ...: fixed per transaction or session under the pinned `TimeZone` and `search_path` |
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

## Not done, on purpose (v0.1.1; added to the list of decision 0008)

- The unforced race test (`tests/test_trust.py::test_the_unforced_race_...`) asserts no split of its outcomes; the forced tests carry
  the property (reviewer P3-2).
- A finer class than `type`, a connect timeout on the validation connection, and the `password=` caller (decision 0008).
- Locking a composite's relation where it is a table (it would prevent the change instead of detecting it); needs the table in the
  closure.

## Found by the closing run (round 6)

The closing run of round 6 failed once: `test_the_unforced_race_never_reports_identical_and_complete_for_relations_that_differ_in_every_committed_state`
raised `EngineError: engine: partition_mismatch` out of `compare.compare` (one failure in the closing run's single execution
of the test; it had passed in the 20 repeat runs, the whole-suite run and the earlier fresh-clone run, so the rate is low and unmeasured). Nothing in round 6 touches that path. The cause, shown by a probe and now by a forced test
(`test_a_partition_attached_between_the_totals_and_the_counts_stops_at_the_structural_guard_and_is_never_identical`): `ALTER TABLE
... ATTACH PARTITION` takes only `SHARE UPDATE EXCLUSIVE` on the parent, which does not conflict with the engine's `ACCESS SHARE`,
and it is not MVCC-safe: a query of the parent inside an open `REPEATABLE READ` snapshot sees the attached partition's rows (the
probe read 2 rows, then 3 after the attach committed). When that lands between the totals statements and the counts statement,
the counts do not add up to the totals and the structural guard in `read_counts` stops the run before the validation under the
locks could report `relation_changed`.

Decision: the outcome is an error (exit 3), never a verdict, so the property the test pins (never `identical`) holds. The test now
accepts exactly this one error and counts it in its histogram; any other error still fails it. The engine is not changed in round 6:
the engine was reviewed as it stands, and mapping the guard to `relation_changed` when the validation finds a change is a
behaviour change that needs its own review. Recorded for v0.1.1: on a partition mismatch run `session.validate` and report
`relation_changed` (exit 2) if it finds a change, and keep the error only when it finds none (a real engine fault).
