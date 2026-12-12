"""Helpers shared by the engine tests: ad-hoc cases loaded as `fixture_loader`, the engine run as `diff_reader`, and the
structural completeness guard (docs/comparison-rules.md sections 1 and 3): every row and every column ends in exactly one
class, and the classes add up to the totals."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import load_fixtures  # noqa: E402

from conftest import connect  # noqa: E402
from table_diff import compare  # noqa: E402


def make_case(name, before, after, key, exclude=(), **extra):
    """A case dict from (columns, rows) pairs, columns as (name, type)."""
    def side(relation, spec):
        columns, rows = spec
        return {"relation": relation, "columns": [{"name": n, "type": t} for n, t in columns], "rows": rows}

    return {"case": name, "kind": "hand", "key": list(key), "exclude": list(exclude), "before": side("before", before),
            "after": side("after", after), **extra}


def load(case):
    """Load `case` as fixture_loader (a fresh schema named by the case) and return the two relation names."""
    with connect("fixture_loader") as loader:
        load_fixtures.load(loader, case)
    return load_fixtures.side_names(case, "before"), load_fixtures.side_names(case, "after")


def run(case, **options):
    before, after = load(case)
    with connect("diff_reader") as reader:
        return compare.compare(reader, before, after, case["key"], case.get("exclude") or (), **options)


def sides_of(case_name):
    case = load_fixtures.read_case(case_name)
    return case, load_fixtures.side_names(case, "before"), load_fixtures.side_names(case, "after")


def assert_partitions(record, connection, before, after):
    """The structural guard: nothing is silently dropped. The row classes add up to each relation's own count(*), the
    column classes are disjoint and cover every column of both relations, and the outcome follows from the counts."""
    from psycopg import sql

    rows = record["rows"]
    for side, name in (("before", before), ("after", after)):
        total = connection.execute(sql.SQL("SELECT count(*) FROM {}.{}").format(sql.Identifier(name[0]), sql.Identifier(name[1]))).fetchone()[0]
        only = rows["only_" + side]
        classes = (rows["paired"] + only + rows["duplicate_rows"][side] + rows["withheld_by_other_side"][side]
                   + rows["null_key_rows"][side])
        assert rows[side] == total == classes, (side, rows)
    assert rows["paired"] == rows["unchanged"] + rows["changed"]
    names = set()
    for name in (before, after):
        names |= {r[0] for r in connection.execute(
            "SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped", list(name)).fetchall()}
    groups = [record["columns"][g] for g in ("key", "compared", "excluded", "one_side", "not_compared")]
    flat = [c for g in groups for c in g]
    assert len(flat) == len(set(flat)) and set(flat) == names, (groups, sorted(names))
    schema = record["schema"]
    assert set(schema["added"]) | set(schema["removed"]) <= set(record["columns"]["one_side"]) | set(record["columns"]["excluded"]) | set(record["columns"]["key"])
    differs = bool(schema["added"] or schema["removed"] or schema["retyped"] or rows["only_before"] or rows["only_after"]
                   or any(record["changed"].values()))
    if record["timed_out"]:
        assert record["complete"] is False
        return
    assert (record["outcome"], record["exit"]) == (("different", 1) if differs else (("incomplete", 2) if record["not_compared"] else ("identical", 0)))
    assert record["complete"] == (not record["not_compared"])
