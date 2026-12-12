# M1 implementation decisions

1. **Cases are data; the matrix is generated, the rest authored.** `fixtures/cases/matrix-*` (312 cases) are written by
   `scripts/gen_matrix.py` from one list of types and samples (`scripts/fixture_types.py` is the shared allowlist), with a
   `--check` drift mode and a pytest drift test. `hand-*` (17 cases: equality edge cases, the plan's acceptance examples and the
   adversarial names) are authored JSON; `streaming-*` (3 cases) are written by `scripts/convert_streaming.py` from the vendored
   phase file. Every case file is canonical (sorted keys, ASCII) except the hand-written ones, which may hold UTF-8 names.
2. **Matrix coverage.** Every supported type (16) is crossed with 9 value and schema kinds (identical, changed, NULL to value,
   value to NULL, NULL on both sides, column added, removed, excluded, reordered) and 8 key kinds (only before, only after,
   duplicate before, after, on both sides, and before with another key's value changed in the after relation (the second half of AE2: the duplicated key is withheld, the other change still counts), NULL key before and after; the plan's "duplicated before with a single row after" is `duplicate-before` itself, and a test requires that no two matrix cases hold the same data); a boolean key has two
   values, so its key cases use two keys. Retypes: 9 comparable pairs, each with an equal and a changed variant, and 15
   incomparable pairs; one case per unsupported type (json, jsonb, interval, timetz, int4[], int4range, point). Enums and
   domains are hand-written (`hand-enum-and-domain-not-compared`, built by the loader from a `types` declaration).
3. **Values.** Integers are JSON numbers, exact decimals strings, floats numbers or the tagged object `{"float": ...}` for
   NaN, the infinities and -0, bytea `{"hex": ...}`, a `timestamp` has no offset and a `timestamptz` has one (the loader refuses
   the other way round, naming the case and the rule), and NULL is JSON null. `int8` samples sit beyond double precision on
   purpose. Values are inserted as bound text parameters cast on the server, and read back as typed Python values compared
   with the file: floats by bit pattern (NaN equals NaN, -0 is not 0), decimals by value and scale, timestamps as instants, `char(n)` padded.
   Unsupported and custom types are compared by their text output.
4. **Identifiers** are only ever composed with `psycopg.sql.Identifier` (schema, relation, column, collation and type
   names); a declared column type is spliced only after it matches the type grammar and an allowlist. Case schemas default to
   the case name, and `hand-adversarial-*` cases name theirs (quotes, a dot, mixed case, Unicode, reserved words).
5. **Streaming cases.** The vendored `retro-correction.json` has typed values but no column types; the converter declares
   them (identifiers and labels `text`, counts and money `int8`, `booking_version` and `revision` `int4`, timestamps
   `timestamptz`, `date` a date, `is_current` a bool). Three tables change between phase 1 and 2: `fct_booking` (keyed
   `booking_id`; `RC1` and `RC3` change `property_region` and nothing else, checked by reading the vendored file in
   `tests/test_fixtures.py`), `mart_booking_daily` (keyed `date, region, currency`; two keys move region, so they are only
   before and only after), `dim_property_history` (keyed `natural_key, revision`; revision 1 is closed, revision 2 appears).
   The vendoring script needs `TDV_RELEASES` (no default host path); `--check` needs nothing. Hashes: `fixtures/SOURCES.json`.
6. **The oracle in M1** is its service, image and pinned mounts only (the `oracle_mounts` negative and the mount rules are
   live); `oracle/check.py`, the replay and their isolation tests are U5 (M2), so the oracle container runs a one-line
   placeholder and `tests/expected/` holds a README.
7. **Test runs need a database**, so `make test`, `make pytest` and `make py` start the whole stack (postgres, secrets, dev,
   oracle) in the run project and run the command inside the dev container; `make collect` and `make fixtures-check` do
   not. `make test` is the checked stack run of `make ci`. `make test-host` budgets all three services because the
   credential test starts a stack.
8. **Budget.** The three running services total 2.20 CPUs and 2560 MiB; the compose check judges them in total on the running
   stack, with the one-shot `secrets` (0.10 CPU, 64 MiB) outside the running total because it has exited.
9. **Guards from the first commit**: `tests/infra/test_tracked_files.sh` also refuses any tracked password material
   (`*.pw`, `pgpass`), `tests/test_text_hygiene.py` and `tests/test_no_line_splitting.py` run on this tree, and the README
   check runs the one command the README shows.
