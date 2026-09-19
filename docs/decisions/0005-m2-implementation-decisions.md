# M2 implementation decisions

1. **The diff record** (docs/comparison-rules.md sections 1 to 6) is one JSON-able dict: `outcome`, `exit`, `complete`,
   `timed_out`, `key`, `excluded`, `schema` (added, removed, retyped as `{column, before, after}` with `format_type` strings,
   `order_changed`), `columns` (the five value classes), `rows` (the partition of each side and the pairing counts),
   `changed` (a count for every compared column, zeros included), `not_compared` (`{code, column}` or `{code, side}`, sorted) and
   `examples`. Column lists and the key are **sorted by name**, so the order a key is declared in, or a relation lists its
   columns in, never reaches the result; example keys are lists of PostgreSQL text output (NULL as `null`) in that sorted key
   order. The report (M3) is rendered from this record.
2. **Expectations are hand-authored, in two forms.** The 17 hand-written and 3 streaming cases have a full `expected.json`
   written by hand. The 312 matrix cases would be 312 near-identical files, so their lines of `tests/expected/matrix.tsv` are
   written by `scripts/make_matrix_expected.py` from one hand-authored rule per case kind; it reads no case file, never runs
   PostgreSQL and shares no code with the replay or the engine, and a shape test fails when the TSV and the script differ.
   The coherence of every expectation (rows add up, the outcome follows from the counts) is tested without any engine.
   `tests/test_cases_engine.py` uses `replay.tsv_line` only to format a record as a TSV line, not any of the replay's rules.
3. **The replay** (`oracle/replay.py`) shares nothing with the engine but the document it follows: its own typed comparison
   (Decimal, floats, instants, UUID, bytes), its own rendering of PostgreSQL text output for the key types the expectations use,
   and a printed-type table. It ran against all 332 expectations on its first run; planted errors in an expectation and in the
   replay itself fail it (`tests/test_replay.py`, M2 controls). It is run by the oracle service (`make oracle-check`) after a
   content walk and a mount-table check adapted from contract-impact-analyzer (decision 0002).
4. **A key retype** is accepted only within {integer, numeric} or {text, varchar} (`key.incomparable_type` otherwise); a key
   column missing on either side is `key.missing_column`; an excluded column that is a key is `exclude.key_column` (the key
   pairs the rows). Retyped, one-sided and excluded columns follow the rules document, section 3.
5. **Excluded columns stay in the schema comparison.** A column excluded and present on one side only is still an added or
   removed column: exclusion is "from value comparison" (R5).
6. **Text under `"C"`.** Text keys are grouped, partitioned, joined and ordered under `COLLATE "C"`; text, varchar and char
   values are compared under it too (`char(n)` keeps PostgreSQL's padding rule: `'a'` and `'a  '` in a `char(3)` are equal).
   Integer and numeric columns of different types are compared through `numeric`.
7. **Statements.** One statement reads the catalog per relation (two queries), one counts rows and NULL-key rows per side, one
   computes every count (the key problems per side, the withheld rows, the pairing and, per compared column, the changed
   count), and examples are separate capped queries. Each is preceded by `set_config('statement_timeout', ...)` with what remains
   of the run's deadline; a cancelled statement or a lock timeout is the deadline.
8. **A run that times out** reports `timed_out` and `complete` false. *Superseded by decision 0006 item 5 (product decision):*
   counts whose statement had finished are kept, and a known difference outranks the time-out; only counts that were not
   computed, and examples not obtained, are `null`. A schema difference found before the data was read is still `different`.
9. **The engine owns its transaction**: the connection must be in autocommit mode (`connection.autocommit_required`), and the
   engine begins `REPEATABLE READ READ ONLY`, sets TimeZone, DateStyle, extra_float_digits, bytea_output, IntervalStyle and its
   own lock and idle timeouts with `set_config(..., true)`, and always rolls back. A test changes every one of the role's
   defaults and shows the result is the same.
10. **A test seam**: `compare(..., _hooks={"after_catalog": fn})` runs `fn` after the catalog has been read, so the snapshot
    test can commit a row from another session between the engine's statements without depending on timing (a lock holder
    cannot sit between two statements of one session). It is unused by the tool.
11. **No string-built SQL**: `tests/test_no_string_built_sql.py` fails on an f-string, `%` formatting, string `+` or a `.format`
    that is not on `sql.SQL(...)` in any module that calls `execute`; aliases are made with `"".join` over constants.
12. **PostgreSQL as the arbiter** (`tests/test_rules_semantics.py`): besides the rules, it showed two things the first reading
    of the manual got wrong, both fixed in the documents: `timetz` values of equal instants in different zones are *not* equal
    (the zone breaks the tie), and a select-list alias shadows a same-named column in `ORDER BY` (the engine's examples were
    ordered by the text of the key until the 20,000-row test showed 10000 before 2000; the aliases are now distinct).
13. **Controls**: `scripts/m2_controls.sh` (24 mutations: each rule of the engine and the replay, a planted error in an
    expectation, the commit-order check). Database controls start a fresh stack from the mutated clone.
14. **The compose check ignores docker's exec bootstrap.** The postgres healthcheck is a `docker exec` every few seconds, and for
    an instant the root `runc:[2:INIT]` process sits in the container's cgroup before it drops to the exec user. A fresh-clone
    `make ci` once collected its facts in that instant and failed `container_user_mismatch`. `scripts/check_compose.py` now skips
    exactly processes named `runc:[...INIT]`; any other root process, and a process whose name only resembles that, still fails
    (a unit test and the control `exec-bootstrap-skipped-by-any-name`).
