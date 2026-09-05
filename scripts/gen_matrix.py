"""The planted-difference matrix (R16, KTD10): fixtures/cases/matrix-*/case.json, generated, never hand-edited.

Every supported type is crossed with each difference kind that applies: value changed, NULL to value, value to NULL, NULL on
both sides, column added, removed, excluded and reordered, and, with the type as the key, key only before, only after,
duplicate before / after / on both sides / before with one row after, and a NULL key. Retypes (comparable and not) and the
unsupported types follow. The expected diff of each case is hand-written (tests/expected/matrix.tsv, M2), not derived here.

Usage: python scripts/gen_matrix.py [--check]    writes fixtures/cases/matrix-*; --check regenerates in memory and fails on any
difference from what is committed (the drift test)."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CASES = REPO / "fixtures" / "cases"
F = lambda text: {"float": text}  # noqa: E731
H = lambda text: {"hex": text}  # noqa: E731

# declared type -> three distinct sample values, written the way a fixture writes them
SAMPLES = {
    "int2": [1, 2, 3],
    "int4": [10, 20, 30],
    "int8": [9007199254740993, 9007199254740994, 9007199254740995],   # beyond double precision on purpose
    "numeric(10,2)": ["1.50", "1.51", "2.00"],
    "float4": [1.5, 2.5, 0.5],
    "float8": [0.1, 0.2, 0.30000000000000004],
    "text": ["alpha", "beta", "gamma"],
    "varchar(10)": ["alpha", "beta", "gamma"],
    "char(5)": ["ab", "cd", "ef"],
    "bool": [True, False],
    "date": ["2026-01-02", "2026-01-03", "2026-01-04"],
    "time": ["10:00:00", "10:00:01", "10:00:02"],
    "timestamp": ["2026-01-02T03:04:05.123456", "2026-01-02T03:04:06.123456", "2026-01-02T03:04:07.123456"],
    "timestamptz": ["2026-01-02T03:04:05.123456+00:00", "2026-01-02T03:04:06.123456+00:00", "2026-01-02T03:04:07.123456+00:00"],
    "uuid": ["00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002",
             "00000000-0000-0000-0000-000000000003"],
    "bytea": [H("00ff"), H("ff00"), H("0f0f")],
}
UNSUPPORTED_SAMPLES = {
    "json": ['{"a":1}', '{"a":2}'], "jsonb": ['{"a": 1}', '{"a": 2}'], "interval": ["1 day", "2 days"],
    "timetz": ["10:00:00+00", "11:00:00+00"], "int4[]": ["{1,2}", "{1,3}"], "int4range": ["[1,3)", "[1,4)"],
    "point": ["(1,2)", "(1,3)"],
}
# (before type, after type, before value, after value) for a retype with equal values; the "changed" variant uses the second pair
COMPARABLE = [
    ("int2", "int4", 5, 5, 5, 6), ("int4", "int8", 5, 5, 5, 6), ("int2", "int8", 5, 5, 5, 6),
    ("int4", "numeric(12,2)", 5, "5.00", 5, "6.00"), ("int8", "numeric", 5, "5", 5, "6"),
    ("numeric(10,2)", "numeric(12,4)", "1.50", "1.5000", "1.50", "1.5100"), ("numeric(10,2)", "int4", "5.00", 5, "5.00", 6),
    ("varchar(10)", "text", "x", "x", "x", "y"), ("text", "varchar(10)", "x", "x", "x", "y"),
]
INCOMPARABLE = [
    ("timestamp", "timestamptz", "2026-01-02T03:04:05", "2026-01-02T03:04:05+00:00"),
    ("timestamptz", "timestamp", "2026-01-02T03:04:05+00:00", "2026-01-02T03:04:05"),
    ("text", "int4", "5", 5), ("int4", "text", 5, "5"), ("char(3)", "text", "x", "x"), ("text", "char(3)", "x", "x"),
    ("date", "timestamp", "2026-01-02", "2026-01-02T00:00:00"), ("float8", "numeric", 1.5, "1.5"),
    ("numeric", "float8", "1.5", 1.5), ("bool", "int4", True, 1), ("int4", "float8", 5, 5.0), ("uuid", "text", "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000001"),
    ("bytea", "text", H("6162"), "ab"), ("float4", "float8", 1.5, 1.5), ("date", "text", "2026-01-02", "2026-01-02"),
]


def slug(declared):
    return declared.replace("(", "").replace(")", "").replace(",", "_").replace("[]", "_array")


def case(name, covers, before, after, key, exclude=()):
    return {"after": after, "before": before, "case": name, "covers": covers, "exclude": list(exclude), "key": list(key),
            "kind": "matrix"}


def side(relation, columns, rows):
    return {"columns": [{"name": n, "type": t} for n, t in columns], "relation": relation, "rows": rows}


def value_cases(declared, values):
    one, two = values[0], values[1]
    slugged = slug(declared)
    base = [[1, one], [2, one], [3, one]]
    cols = [("id", "int4"), ("v", declared)]

    def make(kind, covers, before_rows, after_rows, before_cols=None, after_cols=None, exclude=()):
        name = f"matrix-{slugged}-{kind}"
        return case(name, covers, side("before", before_cols or cols, before_rows),
                    side("after", after_cols or before_cols or cols, after_rows), ["id"], exclude)

    yield make("identical", ["R7"], base, [[3, one], [1, one], [2, one]])
    yield make("value-changed", ["R7", "R9"], base, [[1, one], [2, two], [3, one]])
    yield make("null-to-value", ["R7"], [[1, one], [2, one], [3, None]], [[1, one], [2, one], [3, one]])
    yield make("value-to-null", ["R7"], base, [[1, one], [2, one], [3, None]])
    yield make("null-on-both-sides", ["R7"], [[1, one], [2, None], [3, one]], [[1, one], [2, None], [3, one]])
    extra_cols = cols + [("extra", declared)]
    yield make("column-added", ["R6"], base, [[1, one, one], [2, one, one], [3, one, one]], cols, extra_cols)
    yield make("column-removed", ["R6"], [[1, one, one], [2, one, one], [3, one, one]], base, extra_cols, cols)
    yield make("column-excluded", ["R5"], base, [[1, one], [2, two], [3, one]], exclude=["v"])
    yield make("column-order-changed", ["R6"], base, [[one, 1], [one, 2], [one, 3]], cols, [("v", declared), ("id", "int4")])


def key_cases(declared, values):
    if len(values) < 3:
        values = values + [None]   # a boolean has two values: the third key slot is unused
    a, b, c = values[0], values[1], values[2]
    slugged = slug(declared)
    cols = [("k", declared), ("n", "int4")]

    def make(kind, covers, before_rows, after_rows):
        return case(f"matrix-{slugged}-key-{kind}", covers, side("before", cols, before_rows), side("after", cols, after_rows), ["k"])

    live = [v for v in (a, b, c) if v is not None]
    rows = [[v, i] for i, v in enumerate(live, start=1)]
    yield make("only-before", ["R9"], rows, rows[:-1])
    yield make("only-after", ["R9"], rows[:-1], rows)
    yield make("duplicate-before", ["R3"], rows + [[live[0], 9]], rows)
    yield make("duplicate-after", ["R3"], rows, rows + [[live[0], 9]])
    yield make("duplicate-both", ["R3"], rows + [[live[0], 9]], rows + [[live[0], 8]])
    # the duplicated key is withheld, while another key's change is still counted (the second half of AE2)
    changed = [rows[0]] + [[row[0], 99] for row in rows[1:]]
    yield make("duplicate-before-and-another-key-changed", ["R3", "R12", "AE2"], rows + [[live[0], 9]], changed)
    yield make("null-key-before", ["R3"], rows + [[None, 7]], rows)
    yield make("null-key-after", ["R3"], rows, rows + [[None, 7]])


def retype_cases():
    for before_t, after_t, b1, a1, b2, a2 in COMPARABLE:
        for variant, (bv, av) in (("equal", (b1, a1)), ("changed", (b2, a2))):
            yield case(f"matrix-retype-{slug(before_t)}-to-{slug(after_t)}-{variant}", ["R8"],
                       side("before", [("id", "int4"), ("v", before_t)], [[1, bv]]),
                       side("after", [("id", "int4"), ("v", after_t)], [[1, av]]), ["id"])
    for before_t, after_t, bv, av in INCOMPARABLE:
        yield case(f"matrix-retype-{slug(before_t)}-to-{slug(after_t)}-incomparable", ["R8", "R12"],
                   side("before", [("id", "int4"), ("v", before_t)], [[1, bv]]),
                   side("after", [("id", "int4"), ("v", after_t)], [[1, av]]), ["id"])


def unsupported_cases():
    for declared, values in sorted(UNSUPPORTED_SAMPLES.items()):
        cols = [("id", "int4"), ("v", declared), ("n", "int4")]
        yield case(f"matrix-unsupported-{slug(declared)}", ["R8", "R12"],
                   side("before", cols, [[1, values[0], 1], [2, values[0], 2]]),
                   side("after", cols, [[1, values[0], 1], [2, values[1], 3]]), ["id"])


def generate():
    """{relative path: bytes} of every generated file."""
    cases = []
    for declared, values in SAMPLES.items():
        cases.extend(value_cases(declared, values))
        cases.extend(key_cases(declared, values))
    cases.extend(retype_cases())
    cases.extend(unsupported_cases())
    files = {}
    for item in cases:
        assert item["case"] not in files, item["case"]
        files[f"{item['case']}/case.json"] = (json.dumps(item, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
    return files


def committed():
    return {str(p.relative_to(CASES)): p.read_bytes() for p in sorted(CASES.glob("matrix-*/case.json"))}


def main(argv):
    files = generate()
    if "--check" in argv:
        have = committed()
        problems = sorted(set(files) ^ set(have)) + sorted(k for k in files if k in have and files[k] != have[k])
        for problem in problems[:20]:
            print(f"gen_matrix: drift: {problem}", file=sys.stderr)
        print(f"gen_matrix: {'DRIFT' if problems else 'no drift'} ({len(files)} cases)")
        return 1 if problems else 0
    for stale in committed():
        if stale not in files:
            (CASES / stale).unlink()
            (CASES / stale).parent.rmdir()
    for relative, data in files.items():
        path = CASES / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    print(f"gen_matrix: wrote {len(files)} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
