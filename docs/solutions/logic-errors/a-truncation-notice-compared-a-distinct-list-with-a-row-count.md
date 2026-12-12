---
title: A truncation notice compared a list of distinct key tuples with a count of rows
date: 2026-12-11
category: logic-errors
module: examples and notices (src/table_diff/compare.py example_statement and read_examples; src/table_diff/report.py trim_null_key_examples and truncation_notices)
problem_type: logic_error
component: service_layer
severity: medium
symptoms:
  - "Two rows whose key is NULL, at the default cap, gave examples_truncated for null_key although nothing was cut"
  - "The report said the list was cut at the cap while it held every distinct null key"
root_cause: logic_error
resolution_type: code_fix
tags: [counts, distinct, examples, cap, truncation, notices, report]
---

# A truncation notice compared a list of distinct key tuples with a count of rows

## Problem

Each kind of example list is capped, and the report adds an `examples_truncated` notice when the cap cut a list, so a reader knows the exact count is larger than the list. The notice was derived in the report by comparing the list's length with the count for that kind. For null keys the two measure different things. The list is read with `SELECT DISTINCT` over the key columns, and `null_key_rows` counts rows. Two rows with key `(NULL)` give a count of 2 and a list `[[null]]`, so the report claimed a cut that never happened (M3 review P2-1). This contradicted `docs/report-format.md`.

## Root cause

The notice was computed downstream, by a rule (`len(list) < count`) that holds only when the list and the count enumerate the same units. That held for the other kinds and silently failed for the one kind whose query deduplicates. All tests passed, because no case had two null-key rows sharing one key tuple below the cap.

## Solution

Decide "was it cut?" where the list is read, not by comparison with another query's number (`5e46cb7`, decision 0010 round 1):

- For the null-key kinds only, the engine reads `cap + 1` tuples (`read_examples`: `limits = [cap + 1 if kind.startswith("null_key") else cap ...]`).
- `report.build` trims each null-key list to the cap and records which lists had more (`trim_null_key_examples`). The notice for a null-key kind is exactly "this list was trimmed", or a cap of 0 with null-key rows present.
- The report never shows cap + 1 entries, and `docs/report-format.md` says that a null-key list holds distinct tuples while `null_key_rows` counts rows.

Tests: two null-key rows with one tuple give no notice; a cap of 1 with two distinct tuples gives the notice. A command-level test runs a real cut and a whole list through `table-diff`. Controls: `null-key-notice-from-the-row-count` (report), `null-key-limit-is-the-cap` (engine), `null-key-cut-lost-through-the-command`.

## Prevention

- When a list and a count come from different queries, write down the unit of each (rows, distinct keys, key tuples). Never compare them unless the units are equal.
- To know whether a limit cut something, fetch one more than the limit. That is exact and needs no second count.
- Add a fixture where the units differ: duplicates inside the deduplicated set.
