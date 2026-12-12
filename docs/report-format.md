# Report format, version 1

The report of `table-diff` (`src/table_diff/report.py`, schema `src/table_diff/schemas/report.v1.json`). It is built from the
engine's record (`docs/comparison-rules.md`) and what the command line declared; the JSON and the human text are rendered from
the same dict. Every report is validated against the schema before it is written.

## Bytes

- JSON: one line, keys sorted, ASCII only (every character outside printable ASCII, including DEL, is a `\uXXXX` escape), a
  final newline. No time, host, user, path or connection setting is in it: the same inputs give the same bytes (R14).
- Values and keys are PostgreSQL's text output under UTC, `DateStyle` ISO, `extra_float_digits` 1, hex `bytea` and the `postgres`
  interval style; NULL is JSON `null`.
- Human text: every character of the categories C* and Z* except the space is written `\uXXXX` or `\UXXXXXXXX`, and a backslash
  is doubled, in every relation, column, key, value and type name (R20). Names, keys and values are in double quotes, NULL is bare.
- `--output FILE` writes the report there (a temporary file of its own in the same directory, fsync, rename) and nothing to stdout.
  After an error the error report replaces it, so a CI job never reads a stale verdict.

## Fields of a comparison report

| Field | Meaning |
|---|---|
| `diff_version` | 1 |
| `tool_version` | the tool's version |
| `outcome`, `exit_code` | `identical` 0, `different` 1, `incomplete` 2 |
| `complete` | true when nothing is listed in `not_compared` |
| `timed_out` | the time limit ended the run |
| `before`, `after` | `schema` and `relation` as given (parsed, not resolved) |
| `key`, `excluded` | the declared key columns and the exclusions, sorted |
| `schema` | `added`, `removed`, `retyped` (`column`, `before`, `after`) and `order_changed`; null if the run ended before it was read |
| `columns` | every column once: `key`, `compared`, `excluded`, `one_side`, `not_compared` |
| `rows` | exact counts: `before`, `after`, `paired`, `only_before`, `only_after`, `unchanged`, `changed`, and per side `duplicate_keys`, `duplicate_rows`, `withheld_by_other_side`, `null_key_rows`; null when not computed |
| `changed` | per compared column, the number of paired rows whose value changed |
| `not_compared` | each item has a `code` and, as the code says, a `column`, a `side` or a `class` |
| `examples` | `only_before`, `only_after`, `duplicate_before`, `duplicate_after`, `null_key_before`, `null_key_after` (lists of keys) and `changed` (per column, a list of keys), in key order, up to the cap (a null-key list holds distinct key tuples, while `null_key_rows` counts rows); `changed_values` (per column: `key`, `before`, `after`) only with `--show-values`; null when not computed |
| `notices` | `examples_truncated` with a `kind` (and a `column`) for each list the cap cut: the count is still exact |
| `values_shown` | true only when `--show-values` was given |

A key is a list with one string (or null) per key column, in the order of `key`. Keys are always shown: they can be personal data
(README). `--max-examples 0` gives counts and no keys.

## Not-compared codes

| Code | Meaning |
|---|---|
| `duplicate_key` | a key occurs more than once on a `side`: its rows are counted, never value-compared |
| `null_key` | a row of a `side` has a NULL in a key column |
| `unsupported_type` | a `column` has a type outside the allowlist (docs/comparison-rules.md section 2) |
| `incomparable_retype` | a `column` changed type in a way that cannot be compared |
| `timed_out` | the time limit was reached; counts that were finished are exact and kept |
| `relation_changed` | a relation changed under the run in a way the locks cannot prevent (section 7): nothing it read is reported |
| `opaque_dependency` | the read of a `side` depends on something the tool cannot see through (a `class`, section 7): nothing is read |

## Error report

`{"diff_version": 1, "tool_version": ..., "outcome": "error", "exit_code": 3, "complete": false, "error": {"role": ..., "code": ...}}`,
plus `exception_type` (a class name, nothing else) for `internal_error`. It is printed with `--format json` and written to
`--output`. The same role, code and a fixed message are on stderr (`table-diff: error: ROLE: CODE: MESSAGE`). The message never
holds a value, a name or a connection setting (R20).

## Error codes

| Role | Code | Message |
|---|---|---|
| `before` | `relation_not_found` | the before relation does not exist or the role cannot see it |
| `after` | `relation_not_found` | the after relation does not exist or the role cannot see it |
| `before` | `missing_schema` | the before relation must be written schema.relation |
| `after` | `missing_schema` | the after relation must be written schema.relation |
| `before` | `too_many_parts` | the before relation has more than two name parts |
| `after` | `too_many_parts` | the after relation has more than two name parts |
| `before` | `empty_name` | the before relation has an empty name |
| `after` | `empty_name` | the after relation has an empty name |
| `before` | `too_long` | a name of the before relation is longer than 63 bytes |
| `after` | `too_long` | a name of the after relation is longer than 63 bytes |
| `before` | `nul_character` | the before relation contains a NUL character |
| `after` | `nul_character` | the after relation contains a NUL character |
| `before` | `bad_character` | the before relation contains a character that is not allowed |
| `after` | `bad_character` | the after relation contains a character that is not allowed |
| `before` | `unbalanced_quote` | the before relation has an unbalanced double quote |
| `after` | `unbalanced_quote` | the after relation has an unbalanced double quote |
| `key` | `empty` | no key column was declared |
| `key` | `duplicate_column` | a key column is declared twice |
| `key` | `missing_column` | a key column is not in both relations |
| `key` | `unsupported_type` | a key column has a type that is not compared |
| `key` | `incomparable_type` | a key column has types that cannot be compared with each other |
| `key` | `empty_name` | a key column name is empty |
| `key` | `too_long` | a key column name is longer than 63 bytes |
| `key` | `nul_character` | a key column name contains a NUL character |
| `key` | `bad_character` | a key column name contains a character that is not allowed |
| `key` | `unbalanced_quote` | a key column name has an unbalanced double quote |
| `exclude` | `key_column` | an excluded column is a key column |
| `exclude` | `unknown_column` | an excluded column is in neither relation |
| `exclude` | `too_many_parts` | an excluded column name has more than one part |
| `exclude` | `empty_name` | an excluded column name is empty |
| `exclude` | `too_long` | an excluded column name is longer than 63 bytes |
| `exclude` | `nul_character` | an excluded column name contains a NUL character |
| `exclude` | `bad_character` | an excluded column name contains a character that is not allowed |
| `exclude` | `unbalanced_quote` | an excluded column name has an unbalanced double quote |
| `usage` | `usage_error` | the command line is not valid (see --help) |
| `connection` | `connection_failed` | the database could not be reached or refused the role |
| `connection` | `autocommit_required` | the connection was not in autocommit mode |
| `database` | `permission_denied` | the role may not read a relation it needs |
| `database` | `row_security` | row-level security would filter what the role reads |
| `database` | `database_error` | the database reported an error |
| `engine` | `partition_mismatch` | the counts did not add up to the totals |
| `output` | `write_failed` | the report could not be written |
| `internal` | `internal_error` | an unexpected error stopped the run |
| `internal` | `interrupted` | the run was interrupted |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | identical and complete |
| 1 | at least one difference (schema, keys or values); `complete` says whether something was also not compared |
| 2 | no difference found, but something was not compared |
| 3 | an error (input, usage, connection, database, output or internal) |

The worst wins in the order 3, 1, 2, 0. argparse's own status 2 and an uncaught exception's status 1 never escape.
