---
title: Table Diff Verifier - Plan
type: feat
date: 2026-12-04
topic: table-diff-verifier
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-brainstorm
execution: code
---

# Table Diff Verifier - Plan

## Goal Capsule

- **Objective:** After a data change, a reviewer or CI job can prove exactly what changed between two versions of a table: which keys appeared, disappeared or repeat, which values changed in which columns, and how the schema moved. Whenever something was not compared, the tool says so instead of calling the tables identical.
- **Means:** one offline Python CLI that compares two relations in one PostgreSQL database inside the database, exactly, under a read-only role (KTD4, KTD5, KTD7).
- **Execution profile:** one implementer per milestone (`ce-work`, then `ce-simplify-code`), one full review per milestone with delta checks after fixes, compound once at release (KTD12). Everything runs in Docker through `make`, on branch `feat/table-diff-verifier`, and the orchestrator assigns the DC runner slot.
- **Stop conditions:** two serious failed attempts at one exit check stop that milestone with evidence. Stop and ask the orchestrator if a fix would change product behavior in the Product Contract.
- **Product authority:** the user's approval of the orchestrator's pitch (2026-12-04). There is no requirement doc for this project in `Docs/Requirements/DC/`, and none is added (that tree is read-only). This plan is the source of truth. The user's standing preference is to take recommended defaults.
- **Size constraint:** about the size of contract-impact-analyzer: three milestones and one local PostgreSQL container as the only backing service. A milestone that outgrows that budget cuts scope into Scope Boundaries rather than adding a fourth.
- **Open blockers:** none. The orchestrator accepted every brainstorm decision on 2026-12-04, and Q1 took its recommended default.

---

## Product Contract

### Summary

A CLI compares a *before* and an *after* relation in one PostgreSQL database, on declared key columns. It reports row counts, keys only before, only after, duplicated or null, per-column value changes and schema changes, as stable JSON plus human text, with an exit code a CI job can gate on.
Comparison happens in the database, exactly and typed. Nothing is sampled, and anything not compared makes the result incomplete, never identical.
Its proof is a planted-difference matrix (every difference kind against every supported column type) plus streaming-reference-platform's own phase tables. Hand-written expected diffs are checked by an independent replay.

### Problem Frame

The three released DC projects stop short of the data:

- data-contracts-toolkit says whether a contract change is compatible;
- contract-impact-analyzer says which models and columns *could* be affected;
- streaming-reference-platform builds the tables.

Nothing yet proves what *actually* changed in a table after a change. Today that takes ad-hoc `EXCEPT` queries or row counts. Row counts hide value changes. `EXCEPT` hides duplicates (set semantics) and breaks on columns that have no equality operator. Both treat NULLs, numeric scale, collations and time zones in ways a reviewer rarely checks, so "no rows returned" is read as "identical" when it is not.

The queued `agentic-data-migration` project needs exactly this comparison as its reconciliation step (`Docs/Requirements/DC/Projects/agentic-data-migration.md`). It needs key-level equality with duplicate, missing and extra keys reported, exact value differences, exact integer money and canonical UTC timestamps, execution-metadata columns compared separately from business columns, and a four-way outcome (passed, rejected, incomplete, error) where an interrupted or unsupported evaluation is never a pass.

### Key Decisions

- **Two relations in one PostgreSQL database, not files.** Exact, typed comparison needs declared column types. CSV loses them and Parquet needs a second type system. Users who have files load them with `COPY` first. Governs R1.
- **Keys are declared, never inferred.** A primary key on one side says nothing about the other, and a guessed key turns duplicates into value changes. Governs R2.
- **Rows that cannot be paired are reported, never collapsed.** Duplicate and NULL keys are counted and listed, their rows are not value-compared, and the result is incomplete. Governs R3, R12.
- **Exact by default, no tolerance, no sampling in v0.1.0.** agentic-data-migration's first release requires exact comparison. A tolerance must be per-field and justified, which belongs in a later, deliberate feature. Governs R7, R13.
- **Values compare with PostgreSQL's own typed equality, made deterministic, over an explicit allowlist of types.** For each supported type the plan pins what "equal" means. Text compares byte-exact whatever the column's collation, and a timestamp with time zone compares as an instant. A type outside the allowlist is not compared, and that is visible. Governs R6, R7, R8.
- **A known difference outranks incompleteness in the exit code.** A found difference already proves the tables are not identical, which is what a migration evaluation rejects on. Incompleteness only says the list may be longer, and the report's completeness flag still carries it. This order (3, 1, 2, 0) deliberately differs from contract-impact-analyzer's (3, 2, 1, 0), where "something reached" is not a failure. The README says so, because someone using both tools will assume they match. Governs R11, R20.
- **Non-key values are hidden unless asked for.** Tables hold personal data, and the toolkit redacts sample values by default. Keys and column names are shown so differences can be located; `--show-values` adds before and after values. This is a default taken under the user's standing preference for recommended defaults (Q1, 2026-12-04, relayed by the orchestrator); the user can overturn it. Governs R10, R20.
- **Keys are shown by default, and that is a stated disclosure.** Keys can themselves be personal data. A count-only report is nearly free: the example cap set to zero gives counts with no keys, so no separate mode is built. Governs R10, R20.
- **One read-only snapshot.** Both relations are read in one repeatable-read, read-only transaction, so the comparison never mixes two moments, *provided the relations are locked first* (`LOCK TABLE ... IN ACCESS SHARE MODE` before the snapshot: `TRUNCATE` and table rewrites are not MVCC-safe) and row security is off; a snapshot alone is not the guarantee (decision 0006, rules section 7). A role that can only `SELECT` runs it. Governs R4, R15.

### Requirements

**Inputs**

- R1. One command compares two relations (tables or views, schema-qualified) in one PostgreSQL database, reached through standard connection settings, with no network access other than to that database.
- R2. The key columns are declared on the command line. Each must exist on both sides with a supported type, otherwise the run is an input error.
- R3. A key value that occurs more than once on a side is a duplicate key, and a key with a NULL in any key column is a null key. Both are counted per side and listed. Their rows are never value-compared or silently merged.
- R4. The comparison reads both relations in one repeatable-read, read-only transaction. A role with `SELECT` only can run it, and the tool never writes to the database.
- R5. Columns can be excluded from value comparison by name, for metadata such as run identifiers. Excluded columns are listed in the report as excluded by request and do not make the result incomplete.
- R21. Relation and column names given on the command line are read the way PostgreSQL reads them (an unquoted name is folded to lower case, a double-quoted one is kept exactly) and resolved against the catalog. SQL is never built from unquoted input, and names with quotes, dots, mixed case, Unicode or reserved words work.

**Comparison semantics**

- R6. Columns are matched by name. A column on one side only (added or removed) and a column whose type changed (retyped) are schema differences. Column order is reported but is not a difference.
- R7. Values of a column present on both sides with the same supported type are compared exactly, with NULL equal to NULL and NULL never equal to a value. For each supported type, equality means:
  - integers and numeric: compared by value (so 1, 1.0 and 1.00 are equal);
  - floating point: exact (no tolerance; NaN equals NaN, as in PostgreSQL);
  - text, varchar and char(n): byte-exact, ignoring the column's collation, with no trimming or case folding (except that char(n) keeps PostgreSQL's padding rule);
  - boolean, date, time, uuid and bytea: exact;
  - timestamp: as written;
  - timestamp with time zone: as an instant, whatever the session time zone.
- R8. A retyped column is value-compared only when both types are integer or numeric (compared as exact numbers) or both are text or varchar. Any other retyped column, and any column of a type outside R7's list (json, jsonb, interval, arrays, ranges, geometric types, enums, domains and others), is not compared. It makes the result incomplete.
- R9. For each column the report gives the exact count of keys whose value changed, plus examples. Row counts, counts of keys only before, only after and in both, and counts of unchanged rows are always exact, never estimated.

**Report and exit codes**

- R10. The report is a versioned JSON record with human text rendered from it. It holds:
  - the two relations, the key, excluded columns, and the schema differences;
  - the counts and changes of R9;
  - examples of each difference kind, in key order, up to a cap the user can set;
  - everything not compared, with its reason, and a completeness flag.

  Examples show key values. Non-key values appear only with `--show-values`. The report never contains connection settings or passwords.
- R11. Exit codes:
  - 0: identical and complete;
  - 1: at least one difference found (schema, keys or values);
  - 2: no difference found, but something was not compared;
  - 3: input, configuration or run error.

  The worst wins in the order 3, 1, 2, 0, and Python's own exit codes never escape.
- R12. Anything not compared makes the result incomplete and is listed: duplicate keys, null keys, unsupported or incomparable column types, and a comparison stopped by its time limit. Every listed item has a stable reason code. A difference of any kind, or "identical", is reported only for what was compared.
- R13. The comparison runs inside the database with a stated time limit; it never copies whole tables into the tool. A run that hits the limit is incomplete, not identical. The README states the tested size.
- R14. The same inputs give the same report bytes: no times, sorted output, and values rendered under fixed settings (UTC, ISO dates, full float precision, hex bytea).
- R20. Error messages and reason codes never contain a value from the data, the command line's values, or connection settings; they name the input and the rule. Every key and identifier is always escaped for terminals (all control, format and line-separator characters), and so is every value shown under `--show-values`. The README states the exit order and its difference from contract-impact-analyzer, that keys are shown by default (a disclosure), and how to get a count-only report.

**Proof and packaging**

- R15. Everything runs in Docker under the workspace rules. The database is one pinned PostgreSQL container (the streaming project's 18.6 pin), and tests connect as the role under test over the network. That role can read but not write, and cannot create temporary objects.
- R16. A planted-difference matrix covers every difference kind (R3, R6, R7, R8, R12) against every supported column type, plus PostgreSQL's equality edge cases: numeric scale, NaN and -0, collation, char padding, and timestamps across time zones. Its expected diffs are hand-written before the engine exists.
- R17. An independent replay, run where the tool's code is absent, recomputes every matrix and fixture case's expected diff from the fixture data, and fails when an error is planted in it. Semantic tests reasoned from PostgreSQL's documentation cover the equality rules outside the matrix.
- R18. Real data from streaming-reference-platform's committed phase fixtures, vendored with origin and hash, is compared phase against phase with hand-derived expected diffs.
- R19. From the first commit:
  - the README's commands are run verbatim by CI;
  - a guard fails on any stray tracked file;
  - each conservative rule has a test that an ordinary input stays complete;
  - row and column order of the inputs is permuted to show the result does not depend on it.

### Acceptance Examples

- AE1. **Covers R7, R11.** Given two relations with the same rows in a different physical order, and a numeric column holding 1.0 before and 1.00 after, the result is identical, complete, exit 0.
- AE2. **Covers R3, R11, R12.** Given a *before* relation where one key appears twice, that key is listed as a duplicate on the *before* side and its rows are not value-compared. If nothing else differs, the result is incomplete, exit 2. If another key's value changed, it is exit 1 with completeness false.
- AE3. **Covers R6, R8, R12.** Given a column retyped from integer to bigint with equal values, the report lists the retype and compares the values (no value change), exit 1 for the schema difference. Given a column retyped from timestamp to timestamptz, the retype is listed and the values are not compared, with completeness false.
- AE4. **Covers R9, R18.** Given phase 1 and phase 2 of the streaming `retro-correction` fixture's booking fact, keyed on `booking_id`, the report gives exactly what a hand derivation from the fixture gives: `RC1` and `RC3` changed in `property_region` and nothing else. Row counts are 3 and 3, completeness is true, exit 1.
- AE9. **Covers R5, R11.** Given relations that differ only in an excluded column, the excluded column is listed as excluded by request, the result is identical and complete, exit 0.
- AE5. **Covers R7, R11.** Given a text column holding `'A'` before and `'a'` after under a case-insensitive collation, the value is reported as changed.
- AE6. **Covers R12, R13.** Given a comparison that exceeds its time limit, the result is incomplete with the time-limit reason, exit 2, and no difference count is presented as final.
- AE7. **Covers R8, R12.** Given a jsonb column on both sides, the column is listed as not compared (unsupported type), every other column is compared, and identical other values give exit 2, never 0.
- AE8. **Covers R10.** Without `--show-values`, a changed `amount_minor` shows its key and column but neither value. With it, both values appear, rendered under R14's fixed settings.

### Scope Boundaries

**Deferred for later**

- File inputs (CSV, Parquet), loaded into PostgreSQL by the tool.
- Per-field tolerances for floating point or numeric, frozen in a declared config (agentic-data-migration's later need).
- Comparing only the models a contract-impact-analyzer report reached (an input mapping from report nodes to relations and versions). This is a documented follow-up, not nearly free.
- A representation mapping between before and after, such as a tombstone represented two ways. agentic-data-migration owns that declared mapping, and this tool compares what it is given.
- Wider type support: json, jsonb, interval, arrays, ranges, enums and domains, each with a pinned equality rule.
- Hash-per-key-range optimisation for very large tables, and sampling of any kind.
- More streaming phase scenarios beyond `retro-correction`, as real-data cases.

**Outside this product's identity**

- Comparing across two databases or servers, or warehouses other than PostgreSQL.
- Repairing, reconciling or writing either relation.
- Scheduling, monitoring or alerting.
- Migration features: candidate generation, baselines, phase orchestration (agentic-data-migration).
- Judging whether a difference is acceptable: the tool reports differences, and policy belongs to its caller.

### Dependencies / Assumptions

- PostgreSQL is pinned to the image streaming-reference-platform runs (`postgres:18.6-trixie`, digest-pinned there).
- The streaming phase fixtures are vendored read-only from streaming-reference-platform master. They are JSON with typed values, so loading them into tables follows declared column types.
- The released DC repos live in `Releases/DC/` and are read-only. Only their committed fixtures and `docs/solutions/` are read.

### Sources / Research

- `Docs/Requirements/DC/Projects/agentic-data-migration.md`: its "Incremental and consistency rules", "Candidate and review interfaces" and "Test matrix" set the comparison this tool must serve (key-level equality, duplicate/missing/extra keys, exact money and UTC timestamps, metadata columns separate, incomplete never a pass).
- contract-impact-analyzer `docs/solutions/`: a rule table shared by expectations and oracle is a shared blind spot (shapes R17's semantic tests); a fail-closed default needs an off-path test (R19); order independence per stage (R19); the documented command run verbatim (R19); the tracked-files guard (R19).
- data-contracts-toolkit `docs/format.md`: values redacted by default, verbose mode adds them (shapes the hidden-values default).
- streaming-reference-platform: `booking-analytics/fixtures/expected/*.json` (phase tables with typed values, 11 scenarios) and its PostgreSQL pin and role conventions (`docs/decisions/0001`).

---

## Planning Contract

### Product Contract preservation

Changed (clarifications, no scope change):
- R20 is added: no value is echoed in errors, terminal escaping applies with `--show-values`, and the README carries the disclosures.
- R21 is added: identifiers are read the way PostgreSQL reads them, and SQL is never built from unquoted input.
- Key Decisions record Q1's default and the exit-order difference from contract-impact-analyzer.

The brainstorm's "Deferred to Planning" items are resolved by KTD2 (connection and roles), KTD6 (limits), KTD9 (report) and KTD10 (replay), and are removed. All other IDs and meanings are unchanged.

### Key Technical Decisions

- KTD1. **Toolchain and images.** Every image is built from `python:3.12-slim-trixie@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1`, the digest the other DC repos run.
  - `dev`: the tool's runtime and tests. psycopg 3, binary wheel, exact latest version resolved in M1 and pinned by hash; jsonschema for the report schema; pytest.
  - `oracle`: the standard library only.
  - `postgres`: `postgres:18.6-trixie` at streaming-reference-platform's digest.

  Locks are compiled with hashes inside a container and installed with `--require-hashes`, and `docs/decisions/0001-toolchain-pins.md` records each pin. The tool runs from the repo's image (a `table-diff` shim over `python -m table_diff`, contract-impact-analyzer's approach); there is no wheel.
- KTD2. **Database, roles and secrets.** Every service carries the labels `jobs.team: dc` and `jobs.repo: table-diff-verifier`, plus the run owner token. Each has `memswap_limit` equal to `mem_limit`, and `dev`, `oracle` and test containers run as `${UID}:${GID}`. Budget: `postgres` 1.00 CPU / 1024 MiB, `dev` 1.00 / 1280 MiB, `oracle` 0.20 / 256 MiB, 2.20 CPUs in all.
  - **Bootstrap superuser.** Its password is random per container start and never written to disk or to the repo; `docker-entrypoint` reads it from the environment of a wrapper command. It is used only over the container's local socket by the init scripts.
  - **`fixture_loader`** (LOGIN) creates and owns one schema per fixture case. The init script sets `ALTER DEFAULT PRIVILEGES FOR ROLE fixture_loader` to grant `diff_reader` `USAGE` on new schemas and `SELECT` on new tables.
  - **`diff_reader`** (LOGIN) has `CONNECT`, `USAGE` on fixture schemas and `SELECT` only.
  - **Role settings.** `REVOKE TEMPORARY ON DATABASE ... FROM PUBLIC`, so neither login role can create temporary objects. `diff_reader` also has `statement_timeout`, `lock_timeout` and `idle_in_transaction_session_timeout`, all set as superuser. Privileges are the guarantee. `default_transaction_read_only = on` is defence in depth only, because any role may begin a read-write transaction.
  - **Login passwords.** Password material never touches the repo's NTFS bind mount, where file modes do not hold and libpq would ignore a password file. A one-shot `secrets` step generates the two login passwords into a labelled named volume, and refuses to overwrite.
    - Each client service builds its own `PGPASSFILE` at container start, on a tmpfs with mode 0600, owned by the container user, from the volume entries for the roles it logs in as.
    - `postgres` starts through a root wrapper that reads the two passwords from the volume into the init scripts' environment (read with psql's `\getenv`) before `docker-entrypoint` drops to the `postgres` user.
    - There are no other secrets.
  - **Mounts.** `dev` mounts the repo for tooling, and the superuser password exists nowhere it can read. `postgres` and `oracle` never mount the repo root. A credential-policy test asserts which secrets each service can read.
- KTD3. **Reuse the released DC infrastructure.** Adapt these from contract-impact-analyzer at `Releases/DC/contract-impact-analyzer` master `ea02f31`, read-only, recording each file's origin and SHA-256 in `docs/decisions/0002-infra-provenance.md`:
  - `check_compose.py`, `facts.py`, `docker_facts.sh`, `run_project.sh`, `lib_teardown.sh`, `run_exclusive.sh`, `scratch.sh`, `controls.sh`, `evidence.py`;
  - `check_readme.sh` and the tracked-files guard;
  - `oracle/check.py` and `oracle/manifest.py`;
  - `test_text_hygiene.py` and `test_no_line_splitting.py`.

  `postgres` is added to the checker's policy. It is the one service with a network and no repo mount, and its init mounts are pinned exactly.
- KTD4. **Connection and identifiers (R1, R21).**
  - **Connection.** It comes from libpq's standard environment (`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` or `PGPASSFILE`). The command takes no connection string or password argument, so a password never lands in shell history or process listings. Nothing about the connection enters the report or an error.
  - **Parsing.** Relations are `schema.relation`, and keys and exclusions are column names. Each is parsed by a strict PostgreSQL-identifier parser: an unquoted part is folded to lower case, a double-quoted part is kept exactly with `""` as an escaped quote, and anything else is a usage error.
  - **Resolving.** Names resolve against `pg_catalog` with bound parameters. Every SQL statement is composed with psycopg's `sql.Identifier` and `sql.Literal` only; no f-string reaches the database (a test greps for it).
  - **Adversarial names** (quotes, a dot inside a quoted name, mixed case, Unicode, reserved words such as `select`) are part of the matrix.
- KTD5. **Comparison in one read-only snapshot, inside the database (R4, R7-R9, R13).**
  1. Start a `REPEATABLE READ READ ONLY` transaction, `LOCK TABLE` both relations in `ACCESS SHARE` mode before any query (decision 0006), then set `row_security = off`, `search_path = pg_catalog, pg_temp` and the settings `TimeZone = 'UTC'`, `DateStyle = 'ISO'`, `extra_float_digits = 1`, `bytea_output = 'hex'` and `IntervalStyle = 'postgres'`. Before each statement, set `statement_timeout` to the run's remaining budget (KTD6).
  2. Read both relations' columns and types from the catalog (relation kinds: tables, views, materialized views, partitioned tables).
  3. Compute key problems per side: duplicate keys (`GROUP BY` key `HAVING count(*) > 1`) and null keys.
  4. Withhold every key that is duplicated on either side from pairing on both sides. Its rows count only as duplicate keys, never as only before, only after or in both. Null-key rows are withheld likewise. Pair the remaining rows with a full outer join on key equality.

  Every grouping, partitioning, filtering, joining and ordering over text-family key columns uses `COLLATE "C"` (steps 3, 4 and 6), so a case-insensitive collation can neither pair nor group `'A'` with `'a'`.
  5. Compute every count with one aggregate per kind: each compared column contributes `count(*) FILTER (WHERE b.c IS DISTINCT FROM a.c)`, with text under `COLLATE "C"` and an integer/numeric retype through `::numeric`.
  6. Fetch examples per kind, ordered by key under `COLLATE "C"`, limited by the cap.

  No temporary objects, no writes, no hashing, and nothing is fetched beyond counts and capped examples.
- KTD6. **Limits (R13).** The time limit is `--timeout` (default 300 s), a deadline for the whole run, not for each statement. Before each statement the engine sets `statement_timeout` to the remaining budget, and records `timed_out` when the budget is spent or a statement is cancelled. `timed_out` makes the result incomplete (`complete` false); counts whose statement finished are exact and kept, and a difference they show gives `different` (decision 0006 item 5, superseding the earlier rule that dropped them); counts not computed are never presented. The example cap is `--max-examples` (default 20 per kind), and 0 gives a count-only report with no keys. M3 measures a tested size in the dev budget (target: 1,000,000 rows per side and 20 columns within the default limit) and the README states it.
- KTD7. **Type allowlist and equality rules (R7, R8).**
  - **Allowlisted base types:** `int2`, `int4`, `int8`, `numeric`, `float4`, `float8`, `text`, `varchar`, `bpchar`, `bool`, `date`, `time`, `timestamp`, `timestamptz`, `uuid`, `bytea`.
  - **Comparable retypes:** within `{int2, int4, int8, numeric}`, compared through `numeric`, and within `{text, varchar}`, compared as text `COLLATE "C"`.
  - **Not compared** (reason codes `unsupported_type` and `incomparable_retype`): any other type, including `timetz`, `json`, `jsonb`, `interval`, arrays, ranges, enums, domains and composites, and any other retype.
  - **The rule table is written first, in `docs/comparison-rules.md` (U4),** before the expectations. One module implements it (U6), and `tests/test_rules_semantics.py` pins each rule against PostgreSQL itself (KTD10).
- KTD8. **Exit order and outcomes (R11, R12).**
  - **Outcomes:** `identical` (0), `different` (1), `incomplete` (2), `error` (3). The worst wins in the order error, different, incomplete, identical.
  - **Reason codes for not compared:** `duplicate_key`, `null_key`, `unsupported_type`, `incomparable_retype`, `timed_out`.
  - **Python's own exit codes:** argparse errors and uncaught exceptions map to 3 (`usage_error`, `internal_error` naming the exception type only).

  The README states the order and its difference from contract-impact-analyzer.
- KTD9. **Report v1 (R10, R14, R20).** The JSON record holds `diff_version` 1, `tool_version`, `outcome`, `exit_code` and `complete`, plus:
  - `before` and `after` (schema and name), `key` and `excluded`;
  - `schema` (columns added, removed and retyped with both types, the order change, the not-compared columns with their reason);
  - `rows` (before, after, in both, only before, only after, duplicate and null keys per side, unchanged);
  - `columns` (per compared column, the changed count);
  - `examples` (per kind: key values, plus before and after values only with `--show-values`);
  - `not_compared` (each item with code), `notices`, and `values_shown` (true or false).

  Rendering and checking:
  - Values and keys render as PostgreSQL's text output under KTD5's settings, with NULL as JSON null.
  - The record is validated against `src/table_diff/schemas/report.v1.json` before writing, with sorted keys and ASCII escapes.
  - Human text escapes every character of categories C* and Z* (except space) in identifiers, keys and values.
  - `--output` writes atomically (a temporary file, fsync, rename). An error report carries only the input role and code, and `docs/report-format.md` lists every field and code.
- KTD10. **Proof: expectations first, a replay that is not the engine, and PostgreSQL as the arbiter of the rules (R16-R18).**
  - **Fixtures are data.** `fixtures/cases/<case>/case.json` declares each side's columns (name and PostgreSQL type), its rows as tagged JSON values (exact decimals as strings, `NaN`/`-0`/`Infinity` tagged, bytea as hex, `timestamp` values without an offset and `timestamptz` values with one; the loader rejects an offset on a `timestamp` column, naming the case and the rule), the key, the exclusions and any flags. The loader creates both relations through `fixture_loader` and checks the loaded table against the file with a typed read-back.
  - **The matrix** is produced by a committed generator (`scripts/gen_matrix.py`, with a drift test). It crosses every supported type with each difference kind that applies:
    - value changed, NULL to value, value to NULL;
    - key only before, key only after;
    - duplicate key before, after and on both sides, including a key duplicated before with a single row after (withheld, so exit 2), and keys `'A'` and `'a'` under a case-insensitive collation (two distinct keys, not duplicates);
    - null key;
    - column added, removed, retyped (comparable and incomparable), order changed, excluded;
    - identical.

    The equality edge cases and adversarial names are added as hand-written cases.
  - **Expected diffs are hand-written** before the engine exists: one line per matrix case in `tests/expected/matrix.tsv` (outcome, exit code, counts and not-compared codes), and a full `expected.json` for each hand-written and streaming case. A host test checks the commit order.
  - **The replay** (`oracle/replay.py`, standard library only) recomputes each case's diff from `case.json` with its own typed comparison (`Decimal`, `datetime` instants, byte strings) and must equal the hand-written expectations. It runs in the isolated `oracle` service: no `src/`, no database, a content walk and pinned mounts.
  - **PostgreSQL is the arbiter of the rules.** Because the replay and the engine both follow the rule table, the table itself is checked against PostgreSQL. `tests/test_rules_semantics.py` runs raw SQL as `diff_reader` to show each trap exists and each rule is right:
    - `1.0 = 1.00`;
    - `'NaN'::float8 = 'NaN'` and `-0 = 0`;
    - a nondeterministic ICU collation makes `'A' = 'a'` true while `COLLATE "C"` does not;
    - `char(3)` padding;
    - one instant written in two zones;
    - `jsonb` and `interval` equalities the tool refuses to rely on.
  - **The streaming phase fixture** (`retro-correction`, `fct_booking` phase 1 against phase 2; other scenarios are deferred) are vendored by a host script with origin and SHA-256, converted to `case.json` by a committed converter (with a drift test), and given hand-derived expected diffs.
- KTD11. **Controls, guards and order.**
  - **Controls.** Every milestone has `scripts/m<N>_controls.sh` run in a scratch clone. Each control's target text must occur exactly once, and each must fail at its named assertion.
  - **Guards from M1.** The tracked-files guard, the README-verbatim check and the hygiene tests run in M1.
  - **Off-path tests.** Every conservative rule (duplicate key, null key, unsupported type, incomparable retype, timeout) has a test that an ordinary input it does not touch stays complete at exit 0 or 1.
  - **Permutation.** For the matrix and streaming cases, row insertion order is permuted (reversed and seeded shuffles) and the report bytes must not change. Column order is permuted identically on both sides: every report field must stay byte-identical except the schema's column-order entry, which must equal the value expected for the permuted inputs.
- KTD12. **Process (orchestrator's direction).** Each milestone gets one full review; after fixes, delta checks only. Compound runs once at release. Work happens on `feat/table-diff-verifier`; the release is a local merge to master with no tag, push or wheel.

### High-Level Technical Design

```mermaid
flowchart TB
  A[command line: before, after, key, excluded, flags] --> B[identifier parser]
  B --> C[catalog resolution as diff_reader]
  C --> D[schema diff and type rules]
  D --> E[one read-only snapshot]
  E --> F[key problems per side]
  E --> G[full outer join on key: counts per kind and column]
  E --> H[capped examples in key order]
  F --> I[report v1 and outcome]
  G --> I
  H --> I
  D --> I
  I --> J[JSON and escaped human text, exit code]
```

Outcome from the findings (R11, KTD8):

```mermaid
flowchart TB
  S[run] --> E{input, config or run error?}
  E -->|yes| X3[exit 3 error]
  E -->|no| D{any schema, key or value difference?}
  D -->|yes| X1[exit 1 different, complete flag as found]
  D -->|no| N{anything not compared?}
  N -->|yes| X2[exit 2 incomplete]
  N -->|no| X0[exit 0 identical]
```

### Output Structure

```text
table-diff-verifier/
  Dockerfile, compose.yaml, Makefile, pyproject.toml, requirements*.in/.lock
  src/table_diff/          cli, identifiers, catalog, rules, compare, report, schemas/report.v1.json
  db/init/                 roles, grants and settings (run by the postgres image's init)
  oracle/                  replay.py, check.py, manifest.py
  fixtures/cases/<case>/   case.json (matrix, edge cases, adversarial names, streaming phases)
  fixtures/SOURCES.json    origin and SHA-256 of vendored streaming files
  tests/                   unit, semantic, e2e, expected/, infra/
  scripts/                 secrets.sh, vendor_fixtures.sh, gen_matrix.py, load_fixtures.py, check_compose.py, controls, ...
  docs/                    plans/, decisions/, evidence/, comparison-rules.md, report-format.md
```

### Assumptions

- Comparing `numeric` by value (1.0 equals 1.00) is what reviewers want; a scale-only change is not reported. A stricter mode can follow if someone needs representation changes.
- A view as input is compared as of the snapshot; a volatile view (one that calls `now()`) is the caller's concern.
- 20 examples per kind and a 300 s limit are reasonable defaults; both can be set per run.

### Risks & Dependencies

| Risk | Mitigation |
|---|---|
| A full outer join over two large relations exceeds the dev budget | `statement_timeout` makes it incomplete, never identical; M3 measures and states the tested size; hashing optimisation is a deferred follow-up |
| The replay and the engine share a wrong equality rule | PostgreSQL itself is the arbiter in `tests/test_rules_semantics.py` (KTD10); a planted wrong rule fails there, not only in equality |
| psycopg or PostgreSQL text output changes between versions | Exact pins (KTD1); report bytes are compared in tests, so drift is visible |
| Identifier handling lets SQL through | Only `sql.Identifier`/`sql.Literal` composition, a grep test for string-built SQL, and adversarial-name cases in the matrix |
| M1 grows past contract-impact-analyzer's M1 | Infrastructure is adapted, not rebuilt (KTD3); cuts go to Scope Boundaries |

### Follow-ups from the M1 review

- **M3, command path:** `table-diff` connects as `diff_reader` only, from a runtime passfile holding that one entry (today's `dev` passfile also holds `fixture_loader`'s, which the tests need).
- **M3, README security notes:** keys are shown by default (already required); a role can `ALTER ROLE` itself, including its password, so the role's defaults are not the guarantee (decision 0003, items 10-13); advisory locks and `NOTIFY` are side effects, not data writes.
- **M2, engine:** sets its own session settings and its own READ ONLY, repeatable-read transaction every run, and never relies on the role's defaults; a test shows it with the role's defaults changed.

### Deferred to Implementation

- The exact psycopg version and its hash (resolved in M1, recorded in decision 0001).
- Internal module boundaries and helper names.

---

## Implementation Units

| U-ID | Title | Key files | Depends on |
|---|---|---|---|
| U1 | Scaffold, images, compose and guards | `Dockerfile`, `compose.yaml`, `Makefile`, `scripts/check_compose.py` | — |
| U2 | Database, roles and secrets | `db/init/`, `scripts/secrets.sh`, `tests/test_roles.py` | U1 |
| U3 | Fixture format, loader, matrix and vendored phases | `fixtures/`, `scripts/gen_matrix.py`, `scripts/load_fixtures.py` | U2 |
| U4 | Hand-written expected diffs | `tests/expected/` | U3 |
| U5 | Isolated replay | `oracle/replay.py` | U4 |
| U6 | Identifiers, catalog and type rules | `src/table_diff/identifiers.py`, `catalog.py`, `rules.py` | U4 |
| U7 | Comparison engine | `src/table_diff/compare.py` | U6 |
| U8 | Report, CLI and exit codes | `src/table_diff/report.py`, `cli.py` | U7 |
| U9 | End-to-end cases, limits, docs and release | `tests/test_cases_e2e.py`, `README.md`, `docs/` | U5, U8 |

### Milestone M1 — Foundation, database roles and fixtures

### U1. Scaffold, images, compose and guards

- **Goal:** a repo where everything runs in Docker under the workspace rules, with its guards active from the first commit.
- **Requirements:** R15, R19.
- **Dependencies:** none.
- **Files:**
  - `Dockerfile`, `compose.yaml`, `Makefile`, `pyproject.toml`, `requirements.in`, `requirements.lock`, `.gitignore`, `.dockerignore`
  - `scripts/` (KTD3 list), `tests/infra/negative/*.yaml`, `tests/infra/test_check_compose.py`, `tests/infra/test_tracked_files.sh`, `tests/infra/test_check_readme.sh`, `tests/infra/test_errexit.sh`, `tests/infra/test_control_targets.sh`
  - `tests/test_text_hygiene.py`, `tests/test_no_line_splitting.py`, `README.md` (skeleton with one checked command)
  - `docs/decisions/0001-toolchain-pins.md`, `docs/decisions/0002-infra-provenance.md`
- **Approach:**
  1. Write the images and compose per KTD1 and KTD2.
  2. The Makefile uses `SHELL := bash` with `-euo pipefail`, exports `UID` and `GID`, and runs every multi-command step under the errexit wrapper.
  3. Every CI run gets a unique project name with an owner token, a flock and a trap teardown.
  4. Adapt the checker (KTD3) with `postgres` in its policy, its init mounts pinned, and `oracle` mounts pinned.
- **Patterns to follow:** contract-impact-analyzer's `compose.yaml`, `Makefile`, `scripts/` and `tests/infra/` (read-only, `Releases/DC/contract-impact-analyzer`).
- **Test scenarios:**
  - Each rendered negative control is rejected for its own reason:
    - `privileged`, `cap_add`, `docker_socket`, `host_network`;
    - `repo_mount` (postgres or oracle mounting the root), `oracle_mounts`, `postgres_mounts`;
    - `swap_not_capped`, `over_budget` (running total), `unlabelled`, `user_mismatch`;
    - `stale_image_tree`, `container_replaced`, `published_port_not_loopback`.
  - The tracked-files guard fails on a planted `.pyc`, a scratch directory and a file under `docs/evidence/raw/` outside `m<N>/`, and passes a clean tree.
  - The README check fails when a shown command's exit code differs from the documented one, and when a command cannot run.
- **Verification:** `make ci` passes on a fresh clone with every negative control rejected.

### U2. Database, roles and secrets

- **Goal:** one PostgreSQL with exactly the roles and rights KTD2 states, proven by connecting as each role over the network.
- **Requirements:** R4, R15.
- **Dependencies:** U1.
- **Files:** `db/init/01-roles.sql`, `db/init/02-settings.sql`, `scripts/secrets.sh`, `tests/test_roles.py`, `tests/test_credentials.py`, `docs/decisions/0003-roles-and-secrets.md`.
- **Approach:** implement KTD2 in this order:
  1. the init scripts run by the image;
  2. secrets generated into the named volume (KTD2), refusing to overwrite, and each client's passfile built on its tmpfs at start;
  3. role settings applied as superuser.
- **Test scenarios:** each test connects as the named role over TCP with its own password:
  - a fresh `diff_reader` session shows `default_transaction_read_only = on`;
  - after `BEGIN READ WRITE` (which PostgreSQL permits), `diff_reader` is refused `INSERT`, `UPDATE`, `DELETE`, `CREATE TABLE` and `CREATE TEMP TABLE`, each with SQLSTATE 42501 (insufficient privilege), asserted exactly, so the read-only default cannot mask a privilege mistake;
  - `diff_reader` can `SELECT` a table in a schema `fixture_loader` creates after init (default privileges);
  - a connection with `PGPASSWORD` unset authenticates through the tmpfs passfile, in the working tree and in an ext4 fresh clone;
  - `diff_reader`'s `statement_timeout`, `lock_timeout` and idle-in-transaction timeout are as set;
  - `fixture_loader` can create in its schemas and not in `public`;
  - no role can log in with an empty or wrong password;
  - from `dev`, the superuser password is unreadable;
  - from `oracle`, no secret is readable;
  - `postgres` sees only the two login passwords it needs.
- **Verification:** the role and credential tests pass against a fresh stack.

### U3. Fixture format, loader, matrix and vendored phases

- **Goal:** every case exists as data, loads into PostgreSQL exactly, and is reproducible from committed generators.
- **Requirements:** R16, R18, R21.
- **Dependencies:** U2.
- **Files:**
  - `fixtures/cases/**/case.json`, `fixtures/SOURCES.json`
  - `scripts/gen_matrix.py`, `scripts/vendor_fixtures.sh`, `scripts/convert_streaming.py`, `scripts/load_fixtures.py`
  - `tests/test_fixtures.py`, `tests/infra/test_matrix_drift.sh`, `docs/fixture-format.md`
- **Approach:**
  1. Define the format per KTD10.
  2. The vendoring script reads the streaming repo with `git -C <repo> show <ref>:<path>` only and records origin and hash.
  3. The loader runs as `fixture_loader`, creates one schema per case, inserts with bound parameters and reads back typed. The adversarial-name cases are created through the same identifier composition.
- **Test scenarios:**
  - The matrix generator regenerates byte-identical files; a changed type list fails the drift test.
  - Every case loads, and its typed read-back equals the file: exact decimals, `NaN`, `-0`, padded `char`, timestamps as instants, bytea.
  - The vendored files match `SOURCES.json`.
  - The converted streaming cases match their converter's output.
  - A case whose declared type and value disagree fails to load with the case name and rule, never the value.
- **Verification:** all fixtures load into a fresh stack, and the drift and hash tests pass.

### Milestone M2 — Expected diffs, replay and comparison engine

### U4. Hand-written expected diffs

- **Goal:** the truth exists before any engine code.
- **Requirements:** R16-R18; AE1-AE9.
- **Dependencies:** U3.
- **Files:** `docs/comparison-rules.md`, `tests/expected/matrix.tsv`, `fixtures/cases/<case>/expected.json` (hand-written and streaming cases), `tests/expected/README.md`, `tests/test_expectations_shape.py`, `tests/infra/test_commit_order.sh`.
- **Approach:** first write `docs/comparison-rules.md` from R7, R8, KTD5 and KTD7, then the expectations from it and the fixture data. For the streaming cases, derive them from the phase JSON by hand (`retro-correction` phase 1 against 2: `RC1` and `RC3` change `property_region`). Commit them in a commit with no `src/` file.
- **Test scenarios:**
  - Every case has exactly one expectation, with no extras.
  - The expectations commit precedes the first engine commit.
- **Verification:** the shape and commit-order tests pass.

### U5. Isolated replay

- **Goal:** an independent recomputation of every case.
- **Requirements:** R17.
- **Dependencies:** U4.
- **Files:** `oracle/replay.py`, `oracle/check.py`, `oracle/manifest.py`, `tests/test_replay.py`, `tests/infra/test_oracle_isolation.sh`.
- **Approach:** standard-library comparison over `case.json` per KTD10, run inside `oracle` after the content walk.
- **Test scenarios:**
  - The replay equals every expectation.
  - A planted wrong expectation (one count changed) makes the replay fail.
  - Mounting `src/` into `oracle`, or copying the engine under another name into its view, fails the compose check or the content walk.
- **Verification:** `make oracle-check` passes in isolation, and its controls fail at their assertions.

### U6. Identifiers, catalog and type rules

- **Goal:** names are read and resolved safely, and each column is classified as compared, excluded or not compared, with its reason.
- **Requirements:** R2, R5, R6, R8, R21.
- **Dependencies:** U4.
- **Files:** `src/table_diff/identifiers.py`, `src/table_diff/catalog.py`, `src/table_diff/rules.py` (implementing `docs/comparison-rules.md` from U4), `tests/test_identifiers.py`, `tests/test_catalog.py`, `tests/test_rules_semantics.py`.
- **Approach:** implement KTD4 and KTD7. The rules module is the only place types are classified.
- **Execution note:** write `tests/test_rules_semantics.py` first. Each rule is pinned by raw SQL against PostgreSQL as `diff_reader`, so the rule table is checked by the database, not by itself.
- **Test scenarios:**
  - The parser:
    - `Public.Booking` reads as `public.booking`, and `"Public"."Booking"` keeps its case;
    - `"a""b"."c.d"` reads as schema `a"b` and relation `c.d`;
    - a trailing dot, an empty part, unbalanced quotes and a NUL are usage errors that name no value.
  - A reserved-word column (`select`), a Unicode column and a mixed-case key resolve and compare.
  - A key column missing on one side, or of an unsupported type, is an input error.
  - Retype classification:
    - `int4` to `int8` is comparable;
    - `numeric(10,2)` to `numeric(12,4)` is comparable;
    - `varchar` to `text` is comparable;
    - `timestamp` to `timestamptz`, `text` to `int4`, and `bpchar` to `text` are not comparable.
  - Semantic pins: `1.0 = 1.00`, NaN, -0, ICU case-insensitive versus `C`, `char(3)` padding, one instant in two zones, and `jsonb` and `interval` traps.
  - No string-built SQL anywhere in `src/` (grep test, with a control).
- **Verification:** the identifier, catalog and semantic tests pass.

### U7. Comparison engine

- **Goal:** exact counts and capped examples, from one snapshot, equal to the expectations.
- **Requirements:** R3, R4, R7, R9, R12, R13.
- **Dependencies:** U6.
- **Files:** `src/table_diff/compare.py`, `tests/test_compare.py`, `tests/test_cases_engine.py`, `scripts/m2_controls.sh`.
- **Approach:** implement KTD5 and KTD6. The engine never reads a row beyond counts and examples.
- **Test scenarios:**
  - Covers AE1. Same rows in another order, with 1.0 against 1.00: identical, complete.
  - Covers AE2. A duplicate key before is listed and excluded from value comparison, and another key's change is still counted.
  - Covers AE5. `'A'` against `'a'` under a case-insensitive collation is a change.
  - Covers AE6. A planted slow comparison (a view calling `pg_sleep`, with a 1 s limit) is `timed_out` and incomplete.
  - Two statements that each fit the limit but together exceed it give `timed_out` and incomplete (the deadline is per run).
  - A key duplicated before with a single row after, and nothing else different: exit-2 counts, with no only-after key.
  - Covers AE7. A jsonb column is not compared, and the other columns are.
  - Null keys on either side, and a column that is NULL on both sides, which is unchanged.
  - The engine's counts equal `matrix.tsv` and every `expected.json`, compared two-sided.
  - The snapshot: rows inserted by another session between the engine's queries are not seen (forced with a lock-holding writer, not timing).
  - Order: permuted inputs give identical engine output, per KTD11's row and column rules.
- **Verification:** the engine equals all expectations, and the m2 controls fail at their assertions. The controls are:
  - collation not forced;
  - duplicates paired;
  - null keys paired;
  - retype compared as text;
  - timeout treated as identical;
  - deadline applied per statement;
  - a one-side duplicate paired on the other side;
  - snapshot not repeatable read;
  - unsupported type compared.

### Milestone M3 — Report, CLI and release

### U8. Report, CLI and exit codes

- **Goal:** the command a reviewer or CI runs, with its report and exit code.
- **Requirements:** R1, R10, R11, R12, R14, R20; AE3, AE8, AE9.
- **Dependencies:** U7.
- **Files:** `src/table_diff/report.py`, `src/table_diff/cli.py`, `src/table_diff/__main__.py`, `src/table_diff/schemas/report.v1.json`, `docs/report-format.md`, `tests/test_report.py`, `tests/test_cli.py`, `tests/test_canary.py`.
- **Approach:** implement KTD8 and KTD9. The CLI shape is `table-diff BEFORE AFTER --key COL[,COL...] [--exclude COL]... [--show-values] [--max-examples N] [--timeout SECONDS] [--format human|json] [--output FILE]`.
- **Test scenarios:**
  - Covers AE3. An `int4` to `int8` retype with equal values gives exit 1 with no value change. `timestamp` to `timestamptz` gives exit 1, the column not compared, and completeness false.
  - Covers AE8. Without `--show-values` no non-key value appears anywhere; with it, both values appear, rendered under fixed settings.
  - Covers AE9. A difference only in an excluded column gives exit 0, complete, with the column listed.
  - Precedence:
    - a difference plus a duplicate key gives exit 1 with `complete` false;
    - only a duplicate key gives exit 2;
    - an unknown relation plus anything gives exit 3.
  - Errors:
    - argparse misuse gives exit 3 `usage_error`;
    - a forced exception gives exit 3 `internal_error` naming only the type;
    - a connection that fails (wrong password, unknown host) gives exit 3 with the role `connection` and a code, never the host, user or password.
  - Canary: a marker planted in a value, a key, a column name, a relation name, a password and a connection setting never appears in stderr or in an error report. In a normal report it appears only where shown by design: keys always, values with `--show-values`, identifiers escaped.
  - Human text escapes a planted U+2028, a C1 control and a bidi control in a key, a value and a column name.
  - `--max-examples 0` gives a report with counts and no keys.
  - Every report validates against `report.v1.json`.
- **Verification:** the CLI tests pass, and `docs/report-format.md` matches the code table (a test compares them).

### U9. End-to-end cases, limits, docs and release

- **Goal:** every case passes through the real command, the limits are measured, the docs carry the disclosures, and the release is reviewed and merged locally.
- **Requirements:** R13, R14, R17-R20; AE1-AE9.
- **Dependencies:** U5, U8.
- **Files:** `tests/test_cases_e2e.py`, `tests/test_determinism.py`, `tests/test_release_checklist.py`, `scripts/bench.py`, `scripts/m3_controls.sh`, `README.md`, `docs/release-checklist.md`, `docs/evidence/m3.md`.
- **Approach:**
  1. Run every case through the command as a subprocess with a hard timeout, and compare it with its expectation and the replay.
  2. Measure the tested size with a generated pair of tables at the target size, run in a child with a hard timeout, and record the figures.
  3. The README shows the documented commands, checked verbatim. It states:
     - the exit order and its difference from contract-impact-analyzer;
     - that keys are shown by default, with `--max-examples 0` as the count-only mode;
     - the supported types and the tested size.
- **Test scenarios:**
  - All cases equal their expectations through the command.
  - Report bytes are identical across `PYTHONHASHSEED`, `TZ`, the session's `TimeZone` and `DateStyle` before the tool's `SET LOCAL`, and permuted row and column order (KTD11's rules).
  - Every raw file cited in `docs/evidence/m3.md` is tracked.
  - Every release-checklist row is pinned, with a control in each direction.
  - The m3 controls fail at their assertions:
    - exit order swapped to 3, 2, 1, 0;
    - values shown without the flag;
    - escaping removed;
    - a connection error echoing its settings;
    - an error echoing a value.
- **Verification:** `make ci` passes on a reviewer's fresh clone, the release review passes, and the branch is merged to local master.

---

## Verification Contract

Every command runs through `make` under a run-scoped project (`scripts/run_project.sh`) after the `run_exclusive.sh` preflight. Every result cited in `docs/evidence/` is a committed full log named with its milestone (`docs/evidence/raw/m<N>/...`), with its exit status beside it.

| Gate | Command | Proves | From |
|---|---|---|---|
| Compose and stack | `make check-compose` | KTD2 rules on the running stack in total, every rendered negative control | M1 |
| Host and infra | `make test-host` | errexit, teardown, control targets, tracked-files guard, commit order (M2), oracle isolation (M2) | M1 |
| Tests | `make test` (pytest in `dev` against `postgres`) | roles, credentials, fixtures, rules, engine, report, CLI, cases | M1 |
| Fixture drift | `make fixtures-check` | matrix and streaming conversions regenerate byte-identical; vendored hashes hold | M1 |
| README | `make readme-check` | every README command runs verbatim with its documented exit code | M1 |
| Replay | `make oracle-check` (in `oracle`) | expectations equal an independent recomputation | M2 |
| Controls | `make controls M=m1|m2|m3` | each control fails at its named assertion, in a scratch clone | per milestone |
| Everything | `make ci` | all of the above | M1 |

Exit checks per milestone:

- **M1** (`docs/evidence/m1.md`):
  - `make ci` passes on a fresh clone.
  - Every compose negative control is rejected for its reason, judged against the running `dev`, `postgres` and `oracle` stack in total.
  - The role tests pass as each role over TCP, including `diff_reader` refused write and temp, and the credential-policy test passes.
  - All fixtures load and read back typed. The matrix and streaming drift tests pass, and the vendored hashes match.
  - The tracked-files guard, README check and hygiene tests are active.
  - The m1 controls fail at their assertions:
    - a fixture byte changed;
    - the generator's type list changed;
    - a role granted INSERT;
    - TEMPORARY not revoked;
    - a superuser password readable in `dev`;
    - a compose rule removed;
    - a stray tracked file.
- **M2** (`docs/evidence/m2.md`):
  - Expectations are committed before the engine.
  - `make oracle-check` passes in isolation.
  - The engine equals `matrix.tsv` and every `expected.json`, two-sided.
  - The semantic pins pass against PostgreSQL.
  - Off-path and permutation tests pass.
  - The m2 controls fail at their assertions.
- **M3** (`docs/evidence/m3.md`):
  - Every case passes end to end and equals the replay.
  - The precedence cases, canary and escaping tests pass.
  - Determinism holds.
  - The tested size is measured and stated.
  - The README check passes.
  - The m3 controls fail at their assertions.
  - The reviewer's fresh-clone `make ci` passes.
  - The release checklist is pinned.

The snapshot test forces its interleaving with a lock holder. Any timing-sensitive test runs 20 times in the evidence before it is called green.

---

## Definition of Done

- Each milestone's exit checks pass and are recorded in its evidence file, citing committed full logs. Its review findings are fixed and delta-checked, and `DC/STATUS.md` is updated. Compound runs once, at release.
- R1-R21 and AE1-AE9 each map to a named test or evidence row in `docs/release-checklist.md`.
- Every implementer decision outside this plan is recorded in this plan's KTDs or in `docs/decisions/` in the same commit.
- No abandoned-attempt code, stray fixture or scratch file is in the tree (the tracked-files guard passes). Every generator of a committed file is committed, with its drift test.
- The released repos under `Releases/DC/` are unchanged, apart from read-only `git show` reads.
- The branch is merged to local master with no tag, remote or push. `docker compose down -v` leaves no `jobs.repo=table-diff-verifier` container, network or volume.
