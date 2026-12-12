# table-diff-verifier

After a data change, prove exactly what changed between two versions of a table: which keys appeared, disappeared or repeat, which
values changed in which columns, and how the schema moved. Whenever something was not compared, the tool says so instead of calling
the tables identical. One offline Python command compares two relations of one PostgreSQL database, inside the database, exactly,
under a role that can only read.

Version 0.1.0. Everything runs in Docker; the host needs only Docker, Compose and git. Run `export UID GID=$(id -g)` once in your
shell first (bash sets `UID` without exporting it) and build the images with `make build` (every other `make` target builds the images it needs, tagged for its own run).

## Use

    table-diff BEFORE AFTER --key COL[,COL...] [--exclude COL]... [--show-values] [--max-examples N] [--timeout SECONDS]
               [--format human|json] [--output FILE]

- `BEFORE` and `AFTER` are `schema.relation` (a table, view, materialized view or partitioned table), read the way PostgreSQL reads
  identifiers: an unquoted name is folded to lower case, a double-quoted one is kept exactly (`""` for a quote). Quote them for your
  shell too.
- `--key` declares the key columns. Keys are never inferred: a key that occurs twice on a side, or has a NULL, is listed and its rows
  are never value-compared.
- `--exclude` leaves a column out of the value comparison (metadata such as a run id). It is listed in the report as excluded by
  request and does not make the result incomplete.
- The connection comes from libpq's environment only (`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and `PGPASSFILE` or `PGPASSWORD`).
  There is no connection or password option, so a password never lands in shell history or a process list, and nothing about the
  connection enters a report or an error. In the dev image the command reads a passfile that holds `diff_reader`'s entry only.
- `--timeout` (default 300 s) is a deadline for the whole run. A run that reaches it is incomplete, never identical.
- `--format json` prints the versioned report (`docs/report-format.md`, schema `src/table_diff/schemas/report.v1.json`); `--output FILE`
  writes it there atomically and prints nothing.

### Exit codes (read this if you also use contract-impact-analyzer)

| Code | Meaning |
|---|---|
| 0 | identical and complete |
| 1 | at least one difference was found (schema, keys or values); the report's `complete` says whether something was also not compared |
| 2 | no difference was found, but something was not compared |
| 3 | an error: input, usage, connection, database, output or internal |

The worst wins in the order **3, 1, 2, 0**. This deliberately differs from contract-impact-analyzer's order (3, 2, 1, 0): a difference
that was found already proves the tables are not identical, which is what a migration evaluation rejects on, while incompleteness only
says the list of differences may be longer. Python's own codes never escape: a mistyped option (argparse's 2) and an uncaught
exception (1) are exit 3 with a role and a code, and an error message never contains a value, a name or a connection setting.

### What a run shows

A comparison of the streaming project's `retro-correction` booking fact, phase 1 against phase 2 (bookings `RC1` and `RC3` moved
region). Keys and column names are shown, values are not:

```text
table-diff '"streaming-retro-correction-fct-booking"."before"' '"streaming-retro-correction-fct-booking"."after"' --key '"booking_id"'   # exit 1
table-diff 0.1.0: different (exit 1), complete
before: "streaming-retro-correction-fct-booking"."before"
after: "streaming-retro-correction-fct-booking"."after"
key: "booking_id"
excluded by request: none
values: hidden (keys are shown; --show-values adds before and after values)
schema:
  added columns: none
  removed columns: none
  retyped columns: none
  column order changed: no
rows: before 3, after 3, in both 3 (unchanged 1, changed 2)
  only before: 0
  only after: 0
  duplicate keys: before 0, after 0
  duplicate rows: before 0, after 0
  null-key rows: before 0, after 0
  rows withheld by the other side: before 0, after 0
changed values per column: "amount_minor" 0, "booked_at" 0, "booking_version" 0, "currency" 0, "customer_id" 0, "customer_segment" 0, "property_id" 0, "property_region" 2, "status" 0
not compared:
  nothing
examples (key order, as PostgreSQL prints them):
  only before: none
  only after: none
  duplicate before: none
  duplicate after: none
  null key before: none
  null key after: none
  changed "amount_minor": none
  changed "booked_at": none
  changed "booking_version": none
  changed "currency": none
  changed "customer_id": none
  changed "customer_segment": none
  changed "property_id": none
  changed "property_region": ("RC1") ("RC3")
  changed "status": none
```

With `--show-values` the before and after values of changed examples are added:

```text
table-diff '"streaming-retro-correction-fct-booking"."before"' '"streaming-retro-correction-fct-booking"."after"' --key '"booking_id"' --show-values   # exit 1
table-diff 0.1.0: different (exit 1), complete
before: "streaming-retro-correction-fct-booking"."before"
after: "streaming-retro-correction-fct-booking"."after"
key: "booking_id"
excluded by request: none
values: shown (--show-values)
schema:
  added columns: none
  removed columns: none
  retyped columns: none
  column order changed: no
rows: before 3, after 3, in both 3 (unchanged 1, changed 2)
  only before: 0
  only after: 0
  duplicate keys: before 0, after 0
  duplicate rows: before 0, after 0
  null-key rows: before 0, after 0
  rows withheld by the other side: before 0, after 0
changed values per column: "amount_minor" 0, "booked_at" 0, "booking_version" 0, "currency" 0, "customer_id" 0, "customer_segment" 0, "property_id" 0, "property_region" 2, "status" 0
not compared:
  nothing
examples (key order, as PostgreSQL prints them):
  only before: none
  only after: none
  duplicate before: none
  duplicate after: none
  null key before: none
  null key after: none
  changed "amount_minor": none
  changed "booked_at": none
  changed "booking_version": none
  changed "currency": none
  changed "customer_id": none
  changed "customer_segment": none
  changed "property_id": none
  changed "property_region": ("RC1") ("RC3")
  changed "status": none
  value "property_region" ("RC1"): "north" -> "south"
  value "property_region" ("RC3"): "north" -> "south"
```

Two reordered copies of a table with `1.0` against `1.00` are identical, and a column of a type the tool does not compare (here
`jsonb`) is listed, never silently passed:

```text
table-diff '"hand-numeric-scale-and-row-order"."before"' '"hand-numeric-scale-and-row-order"."after"' --key '"id"'   # exit 0
table-diff 0.1.0: identical (exit 0), complete
before: "hand-numeric-scale-and-row-order"."before"
after: "hand-numeric-scale-and-row-order"."after"
key: "id"
excluded by request: none
values: hidden (keys are shown; --show-values adds before and after values)
schema:
  added columns: none
  removed columns: none
  retyped columns: none
  column order changed: no
rows: before 3, after 3, in both 3 (unchanged 3, changed 0)
  only before: 0
  only after: 0
  duplicate keys: before 0, after 0
  duplicate rows: before 0, after 0
  null-key rows: before 0, after 0
  rows withheld by the other side: before 0, after 0
changed values per column: "n" 0
not compared:
  nothing
examples (key order, as PostgreSQL prints them):
  only before: none
  only after: none
  duplicate before: none
  duplicate after: none
  null key before: none
  null key after: none
  changed "n": none
```

```text
table-diff '"hand-jsonb-not-compared"."before"' '"hand-jsonb-not-compared"."after"' --key '"id"'   # exit 2
table-diff 0.1.0: incomplete (exit 2), not complete
before: "hand-jsonb-not-compared"."before"
after: "hand-jsonb-not-compared"."after"
key: "id"
excluded by request: none
values: hidden (keys are shown; --show-values adds before and after values)
schema:
  added columns: none
  removed columns: none
  retyped columns: none
  column order changed: no
rows: before 2, after 2, in both 2 (unchanged 2, changed 0)
  only before: 0
  only after: 0
  duplicate keys: before 0, after 0
  duplicate rows: before 0, after 0
  null-key rows: before 0, after 0
  rows withheld by the other side: before 0, after 0
changed values per column: "n" 0
not compared:
  unsupported_type column "doc"
examples (key order, as PostgreSQL prints them):
  only before: none
  only after: none
  duplicate before: none
  duplicate after: none
  null key before: none
  null key after: none
  changed "n": none
```

A key that repeats is withheld from pairing and listed, and the run is not complete even though another key changed:

```text
table-diff '"hand-duplicate-key-and-another-change"."before"' '"hand-duplicate-key-and-another-change"."after"' --key '"id"'   # exit 1
table-diff 0.1.0: different (exit 1), not complete
before: "hand-duplicate-key-and-another-change"."before"
after: "hand-duplicate-key-and-another-change"."after"
key: "id"
excluded by request: none
values: hidden (keys are shown; --show-values adds before and after values)
schema:
  added columns: none
  removed columns: none
  retyped columns: none
  column order changed: no
rows: before 4, after 3, in both 2 (unchanged 1, changed 1)
  only before: 0
  only after: 0
  duplicate keys: before 1, after 0
  duplicate rows: before 2, after 0
  null-key rows: before 0, after 0
  rows withheld by the other side: before 0, after 1
changed values per column: "v" 1
not compared:
  duplicate_key side before
examples (key order, as PostgreSQL prints them):
  only before: none
  only after: none
  duplicate before: ("1")
  duplicate after: none
  null key before: none
  null key after: none
  changed "v": ("2")
```

`--max-examples 0` gives counts and no keys at all (every list the cap cut gets a notice; the counts stay exact):

```text
table-diff '"streaming-retro-correction-fct-booking"."before"' '"streaming-retro-correction-fct-booking"."after"' --key '"booking_id"' --max-examples 0   # exit 1
table-diff 0.1.0: different (exit 1), complete
before: "streaming-retro-correction-fct-booking"."before"
after: "streaming-retro-correction-fct-booking"."after"
key: "booking_id"
excluded by request: none
values: hidden (keys are shown; --show-values adds before and after values)
schema:
  added columns: none
  removed columns: none
  retyped columns: none
  column order changed: no
rows: before 3, after 3, in both 3 (unchanged 1, changed 2)
  only before: 0
  only after: 0
  duplicate keys: before 0, after 0
  duplicate rows: before 0, after 0
  null-key rows: before 0, after 0
  rows withheld by the other side: before 0, after 0
changed values per column: "amount_minor" 0, "booked_at" 0, "booking_version" 0, "currency" 0, "customer_id" 0, "customer_segment" 0, "property_id" 0, "property_region" 2, "status" 0
not compared:
  nothing
examples (key order, as PostgreSQL prints them):
  only before: none
  only after: none
  duplicate before: none
  duplicate after: none
  null key before: none
  null key after: none
  changed "amount_minor": none
  changed "booked_at": none
  changed "booking_version": none
  changed "currency": none
  changed "customer_id": none
  changed "customer_segment": none
  changed "property_id": none
  changed "property_region": none
  changed "status": none
notice: the list of examples for changed "property_region" was cut at the cap; the count above is exact (examples_truncated)
```

`--format json` prints the versioned report on one ASCII line (here the same comparison; see `docs/report-format.md` for every field):

```text
table-diff '"streaming-retro-correction-fct-booking"."before"' '"streaming-retro-correction-fct-booking"."after"' --key '"booking_id"' --format json   # exit 1
{"after": {"relation": "after", "schema": "streaming-retro-correction-fct-booking"}, "before": {"relation": "before", "schema": "streaming-retro-correction-fct-booking"}, "changed": {"amount_minor": 0, "booked_at": 0, "booking_version": 0, "currency": 0, "customer_id": 0, "customer_segment": 0, "property_id": 0, "property_region": 2, "status": 0}, "columns": {"compared": ["amount_minor", "booked_at", "booking_version", "currency", "customer_id", "customer_segment", "property_id", "property_region", "status"], "excluded": [], "key": ["booking_id"], "not_compared": [], "one_side": []}, "complete": true, "diff_version": 1, "examples": {"changed": {"amount_minor": [], "booked_at": [], "booking_version": [], "currency": [], "customer_id": [], "customer_segment": [], "property_id": [], "property_region": [["RC1"], ["RC3"]], "status": []}, "duplicate_after": [], "duplicate_before": [], "null_key_after": [], "null_key_before": [], "only_after": [], "only_before": []}, "excluded": [], "exit_code": 1, "key": ["booking_id"], "not_compared": [], "notices": [], "outcome": "different", "rows": {"after": 3, "before": 3, "changed": 2, "duplicate_keys": {"after": 0, "before": 0}, "duplicate_rows": {"after": 0, "before": 0}, "null_key_rows": {"after": 0, "before": 0}, "only_after": 0, "only_before": 0, "paired": 3, "unchanged": 1, "withheld_by_other_side": {"after": 0, "before": 0}}, "schema": {"added": [], "order_changed": false, "removed": [], "retyped": []}, "timed_out": false, "tool_version": "0.1.0", "values_shown": false}
```

An error names the argument and the rule and nothing else:

```text
table-diff '"nowhere"."before"' '"nowhere"."after"' --key id   # exit 3
table-diff: error: before: relation_not_found: the before relation does not exist or the role cannot see it
```

## Disclosures

- **Keys are shown by default.** A key can itself be personal data. `--max-examples 0` is the count-only mode: counts, no keys.
- **Non-key values are hidden unless `--show-values` is given.** Every key, name and value in the human text is escaped (every
  control, format, separator and unassigned character is written `\uXXXX`), so a hostile value cannot rewrite a terminal; the JSON is
  ASCII-only.
- **Read only, by privileges.** Run it as a role with `SELECT` only. The tool begins its own repeatable-read, read-only transaction, locks
  both relations in `ACCESS SHARE` mode first (a snapshot alone is not safe against `TRUNCATE` and table rewrites), and sets its own
  session settings; it never relies on the role's defaults. A role can `ALTER ROLE` itself, including settings and its password, so the
  role's defaults are not the guarantee, its privileges are. Advisory locks and `NOTIFY` are side effects, not data writes.
- **Not compared, by design.** Anything outside the allowlist is listed and makes the result incomplete: `json`, `jsonb`, `interval`,
  `timetz`, arrays, ranges, geometric types, enums, domains, composites and every retype other than integer to integer or numeric,
  text to varchar. Views whose read depends on a function, an operator or a volatile or reading function the tool cannot see through are
  not read (`opaque_dependency`). The rules are `docs/comparison-rules.md`; what each one prevents, detects or leaves as a stated limit is
  its section 7.
- **Supported types:** `int2`, `int4`, `int8`, `numeric` (1.0 equals 1.00), `float4`, `float8` (exact; NaN equals NaN), `text`, `varchar`,
  `char(n)` (text byte-exact whatever the column's collation), `bool`, `date`, `time`, `timestamp` (as written), `timestamptz` (as an
  instant), `uuid` and `bytea`.
- **Tested size:** 1,000,000 rows per side and 20 columns, key indexed or not, inside the default 300 s limit (`scripts/bench.py`,
  `docs/evidence/m3.md` has the measured figures). Nothing is sampled; the comparison runs in the database and only counts and capped
  examples leave it.
- **Known limits and the v0.1.1 list:** `docs/v0.1.1.md`.

## The checked commands

The commands below are run verbatim by `scripts/check_readme.sh` (`make readme-check`, part of `make ci`) and compared with the exit code
written after `# exit`. The walkthrough loads fixture cases, runs the command on them and compares every output above with the files in
`docs/examples/` (a test checks that this README shows those files verbatim):

    $ bash scripts/stack_run.sh python scripts/load_fixtures.py --list # exit 0
    $ bash scripts/stack_run.sh python scripts/walkthrough.py # exit 0
    $ make down # exit 0

`make down` removes the interactive project's network and volumes (and the database volume, if a test run left one); no command here starts a
bare `docker compose`, because the images are tagged per run and compose.yaml refuses to render without the run's tag. Other targets: `make ci` (everything), `make test`, `make test-host`, `make controls M=m1|m2|m3`, `make oracle-check`,
`make fixtures-check`, `make pytest ARGS=...`, `make py ARGS=...`.

## Layout

`src/table_diff/` the engine (`compare.py`), the rules (`rules.py`, `catalog.py`), the report and the command (`report.py`, `cli.py`);
`fixtures/cases/` the planted-difference matrix and the cases; `tests/expected/` the hand-written expectations; `oracle/` the independent
replay that recomputes them where the engine is not present; `docs/` the rules, the decisions, the plan and the evidence per milestone.
