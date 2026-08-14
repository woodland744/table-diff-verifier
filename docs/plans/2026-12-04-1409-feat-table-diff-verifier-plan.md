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
- **Means:** one offline Python CLI that compares two relations in one PostgreSQL database inside the database, exactly, under a read-only role.
- **Product authority:** the user's approval of the orchestrator's pitch (2026-12-04). There is no requirement doc for this project in `Docs/Requirements/DC/`, and none is added (that tree is read-only). This plan is the source of truth. The user's standing preference is to take recommended defaults.
- **Size constraint:** about the size of contract-impact-analyzer: three milestones and one local PostgreSQL container as the only backing service. A milestone that outgrows that budget cuts scope into Scope Boundaries rather than adding a fourth.
- **Open blockers:** none. Q1 under Outstanding Questions has a recommended default that planning may assume.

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
- **A known difference outranks incompleteness in the exit code.** A found difference already proves the tables are not identical, which is what a migration evaluation rejects on. Incompleteness only says the list may be longer, and the report's completeness flag still carries it. (Exit order 3, 1, 2, 0: see R11.)
- **Non-key values are hidden unless asked for.** Tables hold personal data, and the toolkit redacts sample values by default. Keys and column names are shown so differences can be located; `--show-values` adds before and after values (Q1). Governs R10.
- **One read-only snapshot.** Both relations are read in one repeatable-read, read-only transaction, so the comparison never mixes two moments. A role that can only `SELECT` runs it. Governs R4, R15.

### Requirements

**Inputs**

- R1. One command compares two relations (tables or views, schema-qualified) in one PostgreSQL database, reached through standard connection settings, with no network access other than to that database.
- R2. The key columns are declared on the command line. Each must exist on both sides with a supported type, otherwise the run is an input error.
- R3. A key value that occurs more than once on a side is a duplicate key, and a key with a NULL in any key column is a null key. Both are counted per side and listed. Their rows are never value-compared or silently merged.
- R4. The comparison reads both relations in one repeatable-read, read-only transaction. A role with `SELECT` only can run it, and the tool never writes to the database.
- R5. Columns can be excluded from value comparison by name, for metadata such as run identifiers. Excluded columns are listed in the report as excluded by request and do not make the result incomplete.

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

### Outstanding Questions

**Deferred to Planning**

- The connection interface (standard `PG*` settings and how the password is supplied) and the role layout: a fixture owner and the read-only `SELECT` role.
- The default example cap, the default time limit and the tested size of R13.
- The JSON report schema and reason codes, and how examples render.
- How the replay derives expected diffs without the tool's code, and where PostgreSQL semantics must be reasoned rather than replayed, so the replay does not share a rule table with the engine.
- The milestone outline in planning, within three milestones:
  - M1: foundation, database roles and fixtures;
  - M2: expected diffs, replay and comparison engine;
  - M3: report, CLI, limits and release.

**For the user (recommended default may be assumed)**

- Q1. Should non-key values appear in reports by default? Recommended: no. Show keys and columns, and add values with `--show-values`, as the toolkit redacts sample values by default. Alternative: show values by default and add `--redact-values`. That is friendlier for local debugging, but it puts personal data into CI logs unless someone remembers the flag.

### Sources / Research

- `Docs/Requirements/DC/Projects/agentic-data-migration.md`: its "Incremental and consistency rules", "Candidate and review interfaces" and "Test matrix" set the comparison this tool must serve (key-level equality, duplicate/missing/extra keys, exact money and UTC timestamps, metadata columns separate, incomplete never a pass).
- contract-impact-analyzer `docs/solutions/`: a rule table shared by expectations and oracle is a shared blind spot (shapes R17's semantic tests); a fail-closed default needs an off-path test (R19); order independence per stage (R19); the documented command run verbatim (R19); the tracked-files guard (R19).
- data-contracts-toolkit `docs/format.md`: values redacted by default, verbose mode adds them (shapes Q1's default).
- streaming-reference-platform: `booking-analytics/fixtures/expected/*.json` (phase tables with typed values, 11 scenarios) and its PostgreSQL pin and role conventions (`docs/decisions/0001`).
