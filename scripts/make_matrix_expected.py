"""The hand-written expected diffs of the matrix (U4): tests/expected/matrix.tsv, one line per matrix case.

The table below is authored from docs/comparison-rules.md and from the design of each case (what scripts/gen_matrix.py means
a case to be), kind by kind. It reads no case file, runs nothing against PostgreSQL and shares no code with the replay or the
engine; the replay recomputes every line from the case's data, and the engine from the database, and the three must agree.
This script exists so the 312 lines of one rule per kind are written once, in this file, and reviewed here; the TSV is its
committed output, and tests/test_expectations_shape.py fails if the two differ.

Usage: python scripts/make_matrix_expected.py [--check]"""

import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "expected" / "matrix.tsv"
HEADER = ["case", "outcome", "exit", "complete", "rows_before", "rows_after", "paired", "only_before", "only_after",
          "dup_keys_before", "dup_keys_after", "dup_rows_before", "dup_rows_after", "withheld_before", "withheld_after",
          "null_before", "null_after", "unchanged", "changed_rows", "columns", "schema_added", "schema_removed",
          "schema_retyped", "order_changed", "not_compared", "excluded"]

# (slug used in case names, number of distinct live key values the key cases use)
TYPES = [("int2", 3), ("int4", 3), ("int8", 3), ("numeric10_2", 3), ("float4", 3), ("float8", 3), ("text", 3),
         ("varchar10", 3), ("char5", 3), ("bool", 2), ("date", 3), ("time", 3), ("timestamp", 3), ("timestamptz", 3),
         ("uuid", 3), ("bytea", 3)]
# how format_type prints a declared type (PostgreSQL manual, chapter 8 and the table of type aliases)
FORMAT = {"int2": "smallint", "int4": "integer", "int8": "bigint", "numeric": "numeric", "numeric12_2": "numeric(12,2)",
          "numeric12_4": "numeric(12,4)", "numeric10_2": "numeric(10,2)", "float4": "real", "float8": "double precision",
          "text": "text", "varchar10": "character varying(10)", "char3": "character(3)", "bool": "boolean", "date": "date",
          "timestamp": "timestamp without time zone", "timestamptz": "timestamp with time zone", "uuid": "uuid",
          "bytea": "bytea"}
# (before, after, comparable): the retypes of the matrix, in the generator's slugs (decision 0004)
COMPARABLE = [("int2", "int4"), ("int4", "int8"), ("int2", "int8"), ("int4", "numeric12_2"), ("int8", "numeric"),
              ("numeric10_2", "numeric12_4"), ("numeric10_2", "int4"), ("varchar10", "text"), ("text", "varchar10")]
INCOMPARABLE = [("timestamp", "timestamptz"), ("timestamptz", "timestamp"), ("text", "int4"), ("int4", "text"),
                ("char3", "text"), ("text", "char3"), ("date", "timestamp"), ("float8", "numeric"), ("numeric", "float8"),
                ("bool", "int4"), ("int4", "float8"), ("uuid", "text"), ("bytea", "text"), ("float4", "float8"),
                ("date", "text")]
UNSUPPORTED = ["json", "jsonb", "interval", "timetz", "int4_array", "int4range", "point"]


def row(case, outcome, **given):
    values = {h: "0" for h in HEADER}
    values.update({"case": case, "outcome": outcome, "exit": {"identical": "0", "different": "1", "incomplete": "2"}[outcome],
                   "complete": "true", "columns": "", "schema_added": "", "schema_removed": "", "schema_retyped": "",
                   "order_changed": "false", "not_compared": "", "excluded": ""})
    values.update({k: str(v) for k, v in given.items()})
    return values


def value_cases(slug):
    base = {"rows_before": 3, "rows_after": 3, "paired": 3}
    p = f"matrix-{slug}-"
    yield row(p + "identical", "identical", **base, unchanged=3, columns="v=0")
    for kind in ("value-changed", "null-to-value", "value-to-null"):
        yield row(p + kind, "different", **base, unchanged=2, changed_rows=1, columns="v=1")
    yield row(p + "null-on-both-sides", "identical", **base, unchanged=3, columns="v=0")
    yield row(p + "column-added", "different", **base, unchanged=3, columns="v=0", schema_added="extra")
    yield row(p + "column-removed", "different", **base, unchanged=3, columns="v=0", schema_removed="extra")
    yield row(p + "column-excluded", "identical", **base, unchanged=3, columns="", excluded="v")
    yield row(p + "column-order-changed", "identical", **base, unchanged=3, columns="v=0", order_changed="true")


def key_cases(slug, live):
    p = f"matrix-{slug}-key-"
    n = live
    yield row(p + "only-before", "different", rows_before=n, rows_after=n - 1, paired=n - 1, only_before=1, unchanged=n - 1, columns="n=0")
    yield row(p + "only-after", "different", rows_before=n - 1, rows_after=n, paired=n - 1, only_after=1, unchanged=n - 1, columns="n=0")
    yield row(p + "duplicate-before", "incomplete", complete="false", rows_before=n + 1, rows_after=n, paired=n - 1, dup_keys_before=1,
              dup_rows_before=2, withheld_after=1, unchanged=n - 1, columns="n=0", not_compared="duplicate_key:before")
    yield row(p + "duplicate-after", "incomplete", complete="false", rows_before=n, rows_after=n + 1, paired=n - 1, dup_keys_after=1,
              dup_rows_after=2, withheld_before=1, unchanged=n - 1, columns="n=0", not_compared="duplicate_key:after")
    yield row(p + "duplicate-both", "incomplete", complete="false", rows_before=n + 1, rows_after=n + 1, paired=n - 1, dup_keys_before=1,
              dup_keys_after=1, dup_rows_before=2, dup_rows_after=2, unchanged=n - 1, columns="n=0",
              not_compared="duplicate_key:after,duplicate_key:before")
    yield row(p + "duplicate-before-and-another-key-changed", "different", complete="false", rows_before=n + 1, rows_after=n,
              paired=n - 1, dup_keys_before=1, dup_rows_before=2, withheld_after=1, unchanged=0, changed_rows=n - 1,
              columns=f"n={n - 1}", not_compared="duplicate_key:before")
    yield row(p + "null-key-before", "incomplete", complete="false", rows_before=n + 1, rows_after=n, paired=n, null_before=1,
              unchanged=n, columns="n=0", not_compared="null_key:before")
    yield row(p + "null-key-after", "incomplete", complete="false", rows_before=n, rows_after=n + 1, paired=n, null_after=1,
              unchanged=n, columns="n=0", not_compared="null_key:after")


def retype_cases():
    for before, after in COMPARABLE:
        retyped = f"v:{FORMAT[before]}>{FORMAT[after]}"
        yield row(f"matrix-retype-{before}-to-{after}-equal", "different", rows_before=1, rows_after=1, paired=1, unchanged=1,
                  columns="v=0", schema_retyped=retyped)
        yield row(f"matrix-retype-{before}-to-{after}-changed", "different", rows_before=1, rows_after=1, paired=1, changed_rows=1,
                  columns="v=1", schema_retyped=retyped)
    for before, after in INCOMPARABLE:
        yield row(f"matrix-retype-{before}-to-{after}-incomparable", "different", complete="false", rows_before=1, rows_after=1,
                  paired=1, unchanged=1, schema_retyped=f"v:{FORMAT[before]}>{FORMAT[after]}", not_compared="incomparable_retype:v")


def unsupported_cases():
    for slug in UNSUPPORTED:
        yield row(f"matrix-unsupported-{slug}", "different", complete="false", rows_before=2, rows_after=2, paired=2, unchanged=1,
                  changed_rows=1, columns="n=1", not_compared="unsupported_type:v")


def lines():
    out = []
    for slug, live in TYPES:
        out.extend(value_cases(slug))
        out.extend(key_cases(slug, live))
    out.extend(retype_cases())
    out.extend(unsupported_cases())
    names = [r["case"] for r in out]
    assert len(set(names)) == len(names)
    return ["\t".join(HEADER)] + ["\t".join(r[h] for h in HEADER) for r in out]


def main(argv):
    text = "\n".join(lines()) + "\n"
    if "--check" in argv:
        same = OUT.read_text("utf-8") == text
        print("make_matrix_expected: " + ("no drift" if same else "DRIFT"))
        return 0 if same else 1
    OUT.write_text(text, "utf-8")
    print(f"make_matrix_expected: wrote {len(lines()) - 1} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
