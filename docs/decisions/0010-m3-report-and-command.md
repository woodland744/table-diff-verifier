# 0010: M3, the report and the command (U8)

Decisions the plan (KTD8, KTD9) left open, taken while building `src/table_diff/report.py` and `src/table_diff/cli.py`. Each says why.

1. **The report is the engine's record plus a few fields, not a second model.** `outcome`, `complete`, `timed_out`, `schema`, `columns`,
   `rows`, `changed`, `not_compared` and `examples` keep the record's names and shapes; `exit` becomes `exit_code`, and `diff_version`,
   `tool_version`, `before`, `after`, `key`, `excluded`, `notices` and `values_shown` are added. Why: the 332 hand-written expectations
   and the replay are written against the record, and the end-to-end test turns a report back into a record field by field, so a field
   the report lost or invented fails there (`tests/test_cases_e2e.py`).
2. **`before` and `after` are the names as declared**, parsed (folded or unquoted) but never resolved or normalised against the
   catalog; `key` and `excluded` are the engine's sorted lists, or the declared ones, sorted, when the run ended before the schema was
   read. Why: a report names the input it was given, and the same inputs must give the same bytes whatever order the key was declared in.
3. **Truncation is a notice, not a flag on the outcome.** `examples_truncated` (with a `kind`, and a `column` for changed values) is listed
   for every list of examples shorter than the exact count it samples, so `--max-examples 0` reports counts and says the keys were cut.
   The count stays exact. Why: a reader of a count-only report should not have to compare lists with counts to learn that keys exist.
4. **Escaping.** Every character of the categories C* and Z* except the space is written `\uXXXX` (or `\UXXXXXXXX` above the BMP) and
   a backslash is doubled, so a rendered name reads back unambiguously; names, keys and values are in double quotes and NULL is bare.
   JSON is written ASCII-only. Unassigned code points (Cn) are escaped too, so a newer Unicode never lets a new separator through.
5. **Errors.** A fixed message per (role, code), on stderr as `table-diff: error: ROLE: CODE: MESSAGE`; with `--format json` or `--output`
   also an error report (`outcome` `error`, `exit_code` 3, the role and the code, `exception_type` for an internal error and nothing
   else). The table is `report.ERROR_CODES`; `docs/report-format.md` carries the same table and a test compares them, and another
   walks the source for every `EngineError` and fails on a pair that is not in the table.
6. **A refused command line still reaches the declared `--format` and `--output`.** argparse gives up at the first problem, so
   `declared()` reads `--format X`, `--format=X`, `--output F` and `--output=F` from the raw argv after a usage error (a value is
   used only if it is `human`/`json` or does not start with `-`), and nothing else of the argv is looked at or echoed. Why: a CI job
   that asked for a JSON file and mistyped another option must not read the previous run's file.
7. **`--output` writes the report only to the file** (nothing on stdout), through a temporary file of the call's own in the same
   directory (`mkstemp`, fsync, `os.replace`), mode `0666 & ~umask`; the temporary file is removed only if this call created it and
   the write failed. After an error the error report replaces the file. A write that fails is `output: write_failed`, exit 3, with no
   path in the message. A stdout that fails (a full device, a closed pipe) is the same error, and stdout is then pointed at
   `/dev/null` so the interpreter's own flush at exit cannot turn the status into 120.
8. **Exit codes.** `main` returns the code and never raises: 0, 1, 2 from the record, 3 for every error, argparse's status 2 and an
   uncaught exception's 1 included (`usage_error`, `internal_error` naming only the exception's class name when it is a plain
   identifier, `interrupted` for Ctrl-C). `worst()` implements the order 3, 1, 2, 0 for several codes; one comparison gives one code, and the
   output step is the only thing that can raise it (a difference whose report could not be written is 3). `--help` and `--version` exit 0.
9. **Bounds.** `--max-examples` is 0 to 10000 digits-only, `--timeout` is greater than 0 and at most 7 days and finite, so no value can
   build an unbounded statement or an infinite deadline. A connection that does not answer is cut after 15 s unless the environment
   sets `PGCONNECT_TIMEOUT`.
10. **The connection is the PG* environment only**, as KTD4 says; there is no option for a host, user, database or password, and a test
    lists the parser's options and fails on one that looks like one. The `table-diff` shim in the dev image sets `PGPASSFILE` to
    `/run/pgpass/reader`, a file `scripts/dev-entrypoint.sh` writes with `diff_reader`'s entry only (the M1 review's follow-up): the
    command cannot use `fixture_loader`'s password, and a test shows that `PGUSER=fixture_loader` through the command fails to connect.
11. **Errors never echo the declared input.** An unknown relation is `before`/`after: relation_not_found`, a malformed name is
    the argument's role and the rule (`missing_schema`, `unbalanced_quote`, ...), and a server error is `database_error` or
    `permission_denied`; no message contains the text. `tests/test_canary.py` plants a marker in every field the command reads and in
    the environment and searches every output for it.
12. **An option given twice is a usage error** (`--key`, `--format`, `--output`, `--timeout`, `--max-examples`). argparse keeps the last
    silently, and `--key a --key b` could mean one key of two columns. `--exclude` repeats by design; `--show-values` repeats harmlessly.
    Found by the adversarial pass (`tests/test_cli_adversarial.py`).
13. **No stream is trusted.** A closed or full stdout, a closed stderr and an unwritable `--output` are all exit 3 (`output:
    write_failed`, or the plain code when stderr is gone); `__main__` maps even an import-time failure to 3. The exit code is the one
    channel that cannot be closed, so it never says 0 for a report that went nowhere. Found by the adversarial pass.
14. **The README shows real output.** `scripts/walkthrough.py` loads fixture cases, runs the command and compares each output with a
    file of `docs/examples/` (the command line and the output); `--write` regenerates them, which is a deliberate step. The README embeds
    those files verbatim in `text` fences and `tests/test_readme_examples.py` checks both directions (every fence is a file, every file is
    shown, the files are the walkthrough's scenarios). The README check runs the walkthrough with `scripts/stack_run.sh`, so
    `make readme-check` now starts the oracle service too (`--starts "dev oracle postgres"`, 2.20 CPUs of the 3.00 budget).
15. **The tested size** is 1,000,000 rows per side and 20 columns (id plus five int4, three int8, three numeric, two float8, four text,
    one timestamptz, one bool) with an exact planted difference set, key indexed and not indexed, measured by `scripts/bench.py` in a
    child with a hard timeout inside the command's default 300 s deadline; the script asserts every count it quotes. The figures are in
    `docs/evidence/m3.md`. No larger size is claimed.
16. **The release checklist** (`docs/release-checklist.md`) maps R1-R21 and AE1-AE9 to named tests, plus gate rows (G1-G12). A test
    checks that every named test and file exists and pins every status; a gate row has the status of the evidence row it cites. G9-G12
    (the reviewer's fresh-clone `make ci`, the release review, the local merge, compound) stay pending: they are not the implementer's.
17. **M3 controls** (`scripts/m3_controls.sh`): the exit order swapped in the engine and in the command, argparse's 2 and an uncaught
    exception escaping, values kept without the flag (in the report, and in the command), escaping removed, the backslash not doubled,
    unsorted JSON, a connection error and a command line echoed, an error report carrying more than a role and a code, a walkthrough
    output that differs from its example, and a README that shows a different output. Each is run in a scratch clone and must fail at the
    named assertion.
18. **Not done, and why.** Truncating very long keys or values in a report is not done: a 100 MB text key would be printed whole. It is
    on `docs/v0.1.1.md`; the tested size is about rows, not row width.

## Round 1 of the M3 review (P2-1)

A null-key list holds distinct key tuples (`SELECT DISTINCT`), while `null_key_rows` counts rows, so comparing their lengths gave a false
`examples_truncated` for two NULL-key rows with one tuple. The engine now reads one tuple more than the cap for the null-key kinds only;
`report.build` trims the list to the cap and adds the notice exactly when the list was over the cap (or the cap is 0 and the side has null-key
rows). The engine's record therefore holds up to cap + 1 entries for a null-key kind; the report never does. `docs/report-format.md` says so.
