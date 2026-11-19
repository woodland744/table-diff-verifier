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
