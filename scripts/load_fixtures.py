"""Load fixture cases into PostgreSQL as `fixture_loader` and read each back typed (R16, R21, KTD10).

A case is data (docs/fixture-format.md): fixtures/cases/<case>/case.json declares each side's columns and rows, the key and
the exclusions. This loader creates one schema per case (named by the case unless a side says otherwise), creates both
relations with bound parameters and identifier composition only (a name is never spliced into SQL), inserts, and then reads
every row back and compares it, typed, with the file: exact decimals, NaN, -0, padded char, timestamps as instants, bytea.

An error names the case and the rule, never a value. Usage:
  python scripts/load_fixtures.py --list            the case names (no database)
  python scripts/load_fixtures.py [--case NAME]...  load the named cases (default: all) and verify the read-back
"""

import datetime
import decimal
import json
import math
import re
import struct
import sys
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CASES = REPO / "fixtures" / "cases"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture_types  # noqa: E402

NAME_LIMIT = 63                                   # PostgreSQL identifiers are at most 63 bytes
FLOAT_TAGS = {"NaN": "NaN", "Infinity": "Infinity", "-Infinity": "-Infinity", "-0": "-0"}
TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?P<zone>Z|[+-][0-9]{2}:[0-9]{2})?(?![\s\S])")
HEX = re.compile(r"(?:[0-9a-f]{2})*(?![\s\S])")


class FixtureError(Exception):
    """A case that cannot be loaded or does not read back as written: names the case and the rule, never a value."""

    def __init__(self, case, rule):
        self.case, self.rule = case, rule
        super().__init__(f"{case}: {rule}")


def case_names():
    return sorted(p.parent.name for p in CASES.glob("*/case.json"))


def read_case(name):
    try:
        data = json.loads((CASES / name / "case.json").read_bytes())
    except (OSError, ValueError):
        raise FixtureError(name, "case file unreadable") from None
    if not isinstance(data, dict) or data.get("case") != name:
        raise FixtureError(name, "case file does not name its directory")
    return data


def type_of(case, declared, custom):
    parts = fixture_types.split(declared)
    if parts is None or fixture_types.family(parts[0], custom) is None:
        raise FixtureError(case, "unsupported column type")
    return parts[0], parts[1], fixture_types.family(parts[0], custom)


def decode(case, family, base, modifier, value):
    """The Python value a fixture value stands for (what the read-back must equal), or FixtureError naming the rule."""
    if value is None:
        return None
    try:
        if family == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError
            return value
        if family == "numeric":
            if not isinstance(value, str):
                raise ValueError
            return decimal.Decimal(value)
        if family == "float":
            if isinstance(value, dict):
                return {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf, "-0": -0.0}[value["float"]]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError
            return float(value)
        if family in ("text", "bpchar"):
            if not isinstance(value, str):
                raise ValueError
            return value.ljust(int(modifier or 1)) if family == "bpchar" else value
        if family == "boolean":
            if not isinstance(value, bool):
                raise ValueError
            return value
        if family == "date":
            return datetime.date.fromisoformat(value)
        if family == "time":
            return datetime.time.fromisoformat(value)
        if family in ("timestamp", "timestamptz"):
            match = TIMESTAMP.match(value)
            if match is None:
                raise ValueError
            has_offset = match.group("zone") is not None
            if family == "timestamp" and has_offset:
                raise FixtureError(case, "a timestamp value must not carry a UTC offset")
            if family == "timestamptz" and not has_offset:
                raise FixtureError(case, "a timestamptz value must carry a UTC offset")
            return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if family == "uuid":
            return uuid.UUID(value)
        if family == "bytea":
            if not isinstance(value, dict) or not isinstance(value.get("hex"), str) or HEX.match(value["hex"]) is None:
                raise ValueError
            return bytes.fromhex(value["hex"])
        if family in ("unsupported", "custom"):
            if family == "custom" and isinstance(value, int) and not isinstance(value, bool):
                return str(value)   # a domain over an integer: read back as its output text
            if not isinstance(value, str):
                raise ValueError
            return value
    except FixtureError:
        raise
    except (ValueError, TypeError, KeyError, decimal.InvalidOperation):
        raise FixtureError(case, f"a value of type {base} is not written as its type requires") from None
    raise FixtureError(case, "unsupported column type")


def input_text(family, value):
    """The PostgreSQL input text of a decoded value (inserted as a bound parameter and cast on the server)."""
    if value is None:
        return None
    if family == "bytea":
        return "\\x" + value.hex()
    if family == "float":
        return "-0" if value == 0 and math.copysign(1.0, value) < 0 else repr(value) if math.isfinite(value) else \
            ("NaN" if math.isnan(value) else "Infinity" if value > 0 else "-Infinity")
    if family == "boolean":
        return "true" if value else "false"
    if family in ("timestamp", "timestamptz"):
        return value.isoformat(sep="T")
    return str(value)


def same(family, expected, found):
    """Typed equality for the read-back: floats by bit pattern (so NaN equals NaN and -0 is not 0), decimals by value and scale."""
    if expected is None or found is None:
        return expected is None and found is None
    if family == "float":
        return struct.pack("<d", float(found)) == struct.pack("<d", expected) or (math.isnan(found) and math.isnan(expected))
    if family == "numeric":
        return isinstance(found, decimal.Decimal) and expected.as_tuple() == found.as_tuple()
    if family in ("timestamp", "timestamptz"):
        return expected == found and (expected.tzinfo is None) == (found.tzinfo is None)
    return type(expected) is type(found) and expected == found


def validate(case):
    """The declared structure of a case: every rule that can be checked without a database."""
    name = case.get("case")
    custom = set((case.get("types") or {}))
    for field in ("before", "after"):
        side = case.get(field)
        if not isinstance(side, dict) or not isinstance(side.get("columns"), list) or not isinstance(side.get("rows"), list):
            raise FixtureError(name, f"{field} side is not columns and rows")
        names = [c.get("name") for c in side["columns"]]
        if len(set(names)) != len(names) or not all(isinstance(n, str) and 0 < len(n.encode()) <= NAME_LIMIT for n in names):
            raise FixtureError(name, f"{field} columns are not distinct names")
        for row in side["rows"]:
            if not isinstance(row, list) or len(row) != len(names):
                raise FixtureError(name, f"{field} row does not match its columns")
            for column, value in zip(side["columns"], row):
                base, modifier, family = type_of(name, column.get("type"), custom)
                decode(name, family, base, modifier, value)
    for column in case.get("key") or []:
        for field in ("before", "after"):
            if column not in [c["name"] for c in case[field]["columns"]]:
                raise FixtureError(name, "a key column is missing from a side")
    return case


def side_names(case, field):
    side = case[field]
    return side.get("schema") or case["case"], side["relation"]


def load(connection, case):
    """Create and fill both relations of `case` as the connected role, then verify the typed read-back."""
    from psycopg import sql

    name = case["case"]
    validate(case)
    custom = set((case.get("types") or {}))
    schemas = {side_names(case, f)[0] for f in ("before", "after")}
    for schema in sorted(schemas):
        connection.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    first = sorted(schemas)[0]
    for collation, spec in sorted((case.get("collations") or {}).items()):
        connection.execute(sql.SQL("CREATE COLLATION {}.{} (provider = icu, locale = {}, deterministic = false)").format(
            sql.Identifier(first), sql.Identifier(collation), sql.Literal(spec["locale"])))
    for type_name, spec in sorted((case.get("types") or {}).items()):
        if "enum" in spec:
            connection.execute(sql.SQL("CREATE TYPE {}.{} AS ENUM ({})").format(
                sql.Identifier(first), sql.Identifier(type_name), sql.SQL(", ").join(sql.Literal(v) for v in spec["enum"])))
        else:
            connection.execute(sql.SQL("CREATE DOMAIN {}.{} AS {}").format(
                sql.Identifier(first), sql.Identifier(type_name), sql.SQL(spec["domain"])))
    for field in ("before", "after"):
        schema, relation = side_names(case, field)
        columns = case[field]["columns"]
        definitions = []
        for column in columns:
            declared = column["type"]
            base, _, family = type_of(name, declared, custom)
            type_sql = sql.SQL("{}.{}").format(sql.Identifier(first), sql.Identifier(base)) if family == "custom" else sql.SQL(declared)
            collate = sql.SQL(" COLLATE {}.{}").format(sql.Identifier(first), sql.Identifier(column["collation"])) \
                if column.get("collation") else sql.SQL("")
            definitions.append(sql.SQL("{} {}{}").format(sql.Identifier(column["name"]), type_sql, collate))
        connection.execute(sql.SQL("CREATE TABLE {}.{} ({})").format(
            sql.Identifier(schema), sql.Identifier(relation), sql.SQL(", ").join(definitions)))
        for row in case[field]["rows"]:
            params, marks = [], []
            for column, value in zip(columns, row):
                base, modifier, family = type_of(name, column["type"], custom)
                params.append(input_text(family, decode(name, family, base, modifier, value)))
                cast = sql.SQL("{}.{}").format(sql.Identifier(first), sql.Identifier(base)) if family == "custom" else sql.SQL(column["type"])
                marks.append(sql.SQL("CAST(%s AS {})").format(cast))
            connection.execute(sql.SQL("INSERT INTO {}.{} VALUES ({})").format(
                sql.Identifier(schema), sql.Identifier(relation), sql.SQL(", ").join(marks)), params)
        read_back(connection, case, field, custom)


def read_back(connection, case, field, custom):
    from psycopg import sql

    name = case["case"]
    schema, relation = side_names(case, field)
    columns = case[field]["columns"]
    selects = []
    for column in columns:
        base, _, family = type_of(name, column["type"], custom)
        ident = sql.Identifier(column["name"])
        selects.append(sql.SQL("{}::text").format(ident) if family in ("unsupported", "custom") else ident)
    with connection.cursor() as cursor:
        cursor.execute(sql.SQL("SELECT {} FROM {}.{}").format(sql.SQL(", ").join(selects), sql.Identifier(schema), sql.Identifier(relation)))
        found = cursor.fetchall()
    expected = []
    for row in case[field]["rows"]:
        decoded = []
        for column, value in zip(columns, row):
            base, modifier, family = type_of(name, column["type"], custom)
            decoded.append((family, decode(name, family, base, modifier, value)))
        expected.append(decoded)
    if len(found) != len(expected):
        raise FixtureError(name, f"{field} read back with another row count")
    remaining = list(found)
    for decoded in expected:
        for index, candidate in enumerate(remaining):
            if all(same(f, e, c) for (f, e), c in zip(decoded, candidate)):
                del remaining[index]
                break
        else:
            raise FixtureError(name, f"{field} does not read back as written")


def main(argv):
    if "--list" in argv:
        print("\n".join(case_names()))
        return 0
    wanted = [argv[i + 1] for i, a in enumerate(argv) if a == "--case"] or case_names()
    import psycopg

    failures = 0
    with psycopg.connect(user="fixture_loader", autocommit=True, connect_timeout=15) as connection:
        for name in wanted:
            try:
                load(connection, read_case(name))
            except FixtureError as error:
                print(f"load_fixtures: {error}", file=sys.stderr)
                failures += 1
    print(f"load_fixtures: {len(wanted) - failures} of {len(wanted)} cases loaded and read back")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
