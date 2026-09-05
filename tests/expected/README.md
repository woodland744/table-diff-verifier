# Hand-written expected diffs

Written from `docs/comparison-rules.md` and the design of each case, before the replay and before any engine code
(`tests/infra/test_commit_order.sh` checks the order in git).

- `matrix.tsv`: one line per matrix case (312), tab-separated, header first: outcome, exit code, `complete`, the row counts
  of the partition in section 1 of the rules, per-column changed counts (`col=n`), schema differences (`added`, `removed`,
  `retyped` as `col:before>after`), `order_changed`, not-compared items (`code:column` or `code:side`) and exclusions. The
  lines are written by `scripts/make_matrix_expected.py` from one hand-authored rule per case kind (it reads no case file and
  runs nothing against PostgreSQL); `tests/test_expectations_shape.py` fails when the TSV and the script differ.
- `fixtures/cases/<case>/expected.json`: the full expected diff record of each hand-written case (17) and streaming case (3),
  including examples. Streaming ones are derived from the scenario's own description: `RC1` and `RC3` change
  `property_region` in `fct_booking`; two keys of `mart_booking_daily` move region; `dim_property_history` revision 1 is
  closed and revision 2 appears.

The record's fields are those of the engine's result (`docs/comparison-rules.md` sections 1, 3, 4, 5 and 6). Column lists
and the key are sorted by name, so the declared order of key columns does not matter; example keys are lists of PostgreSQL
text output (null as `null`).
