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

## 7. The snapshot, and every way a read can differ from what a relation holds (R4, R13)

Both relations are read in one `REPEATABLE READ`, `READ ONLY` transaction (13.2.2, "Repeatable Read Isolation Level": every
statement sees the snapshot of the first, so rows committed meanwhile are invisible), under settings the tool sets itself
(UTC, ISO, `extra_float_digits = 1`, hex `bytea`, `row_security = off`, `search_path = pg_catalog, pg_temp`), never the role's
defaults. The deadline is for the whole run; each statement is given the time that remains.

A snapshot alone is not enough. The manual says so (13.6, "Caveats"): `TRUNCATE` and the table-rewriting forms of `ALTER TABLE`
are **not MVCC-safe**, so a snapshot taken before such a command commits reads the new, empty or rewritten file as if it were
the old state. The general point: *what `diff_reader` reads is not always what the relation holds, and the engine could not
tell.* Everything below is a way that happens; each is **prevented**, **detected** (the result is incomplete, or the run is an
error) or a **stated limit** (documented for the README, not checked). `complete` is true only when nothing was detected: the
stated limits are what the tool does not claim.

A **view** is compared as *what the view returns to `diff_reader`*: its definition, its owner's rights and any filtering in it
are part of its meaning.

| # | The read is narrowed or shifted by | Status | How, and the test |
|---|---|---|---|
| 1 | a concurrent `TRUNCATE`, rewriting `ALTER TABLE` or other DDL that is not MVCC-safe, committing after the snapshot | **prevented** | the engine takes `LOCK TABLE ... IN ACCESS SHARE MODE` on both relations, in the transaction, *before* the statement that takes the snapshot; such DDL waits for it or is waited for. `tests/test_consistency.py`: a holder session that truncates and reloads, committing while the engine waits; and one that rolls back |
| 2 | a rename of a table or column committing between the catalog read and the data read | **prevented** | the catalog is read after the lock, in the snapshot: the rename waits. A column renamed while the engine waits is seen whole (test) |
| 3 | a relation dropped and recreated under the same name during the run | **prevented** for tables, partitioned tables and views (`DROP` needs the lock the engine holds; a drop committed before it is simply the new relation, test); **detected** for materialized views (below) |
| 4 | a lock that cannot be had in time | **detected**: `lock_timeout` is what remains of the run's deadline; the result is `incomplete`, `timed_out`, never an error and never identical (test) |
| 5 | a **materialized view**, which cannot be locked (`LOCK` refuses it, SQLSTATE 42809), and a view over one (the lock on a view does not reach a materialized view) | **detected**: the in-snapshot `relfilenode` and existence of the materialized view, and of every materialized view a view depends on (found through `pg_depend` and the rewrite rules, recursively), is compared after the last data statement with the committed catalog (`pg_relation_filenode`); a refresh or a recreation gives `relation_changed`: incomplete, nothing reported (tests). A view or a materialized view shows the last stored state, not the tables it was built from: **stated limit** (a stale materialized view is compared as stored) |
| 6 | **row-level security**: rows filtered by a policy, or all rows when it is enabled with no policy | **prevented**: `row_security = off` makes PostgreSQL raise 42501 instead of filtering, whenever a policy would apply to the role (a table, a forced table, a `security_invoker` view over one); the engine reports `row_security`. A partition's own policy is not applied when it is read through its parent (PostgreSQL applies the parent's), so nothing is filtered there (tests for each) |
| 7 | **column privileges** | **detected**: a column the role may not select is an error, `permission_denied`, not an absent column (test) |
| 8 | **security barrier and invoker views**, and views that filter | the view's meaning: **stated limit** (a view is compared as what it returns to `diff_reader`, row filters of its own included); a `security_invoker` view over a table with row-level security is refused (6) |
| 9 | **inheritance**: rows of child tables in a parent's `SELECT` | **stated limit**: the relation is read as `SELECT` reads it, children included, `ONLY` is not used (test); a child added or removed during the run is covered by the lock only for children that exist when it is taken |
| 10 | **partitions** | **prevented**: the lock on a partitioned table takes its partitions, so a concurrent `TRUNCATE` of one waits (test); a partition attached or detached during the run is not blocked by the lock and is **detected** only as far as it makes two statements disagree (the row partition identity then fails, an error); otherwise the state read is one that existed |
| 11 | **foreign tables** | **refused by construction**: the tool reads relation kinds `r`, `v`, `m` and `p` only, so a foreign table is `relation_not_found`; not exercised, because creating a foreign table needs a foreign data wrapper and `CREATE EXTENSION`, which `fixture_loader` may not do (superuser only). A view over a foreign table reads remote data outside the snapshot: **stated limit** |
| 12 | **temporary tables and a shadowing `search_path`** | **prevented**: every relation is named schema-qualified from the catalog, never resolved through `pg_temp` or the path; the engine's own operators and functions resolve through `search_path = pg_catalog, pg_temp`, so an operator `=` placed in an earlier schema by the role's default cannot redefine equality (test). `diff_reader` has no `TEMPORARY` privilege at all |
| 13 | **rules and `INSTEAD` rules** | a view is its `SELECT` rule: **stated limit** (8) |
| 14 | functions, `now()` or randomness inside a view | the caller's concern: **stated limit** |
| 15 | the run holding a lock that delays someone's DDL | **stated limit**: the shared lock lasts as long as the run, which the deadline bounds |

The relations are locked one after the other, in the order given; a deadlock with a session that locks them in the opposite
order is broken by PostgreSQL and is reported as a time-out (a lock that could not be had).
