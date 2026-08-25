"""The column types the fixtures may declare, and how a fixture value of each is written, inserted and read back (KTD10).

The supported types are the allowlist of KTD7 (what the engine compares); the unsupported ones are declared so that a case can
show them not being compared. A fixture value is JSON: integers as numbers, exact decimals as strings, floats as numbers or as
the tagged object {"float": "NaN" | "Infinity" | "-Infinity" | "-0"}, bytea as {"hex": "00ff"}, a timestamp without an offset,
a timestamptz with one, everything else as a string or boolean. NULL is JSON null. Used by scripts/load_fixtures.py (the
loader) and by tests/test_fixtures.py, which checks that the matrix generator covers exactly this list."""

import re

# base name -> (family, value kind). The family is what the type's equality rule is keyed on in docs/comparison-rules.md.
SUPPORTED = {
    "int2": "integer", "int4": "integer", "int8": "integer", "numeric": "numeric", "float4": "float", "float8": "float",
    "text": "text", "varchar": "text", "char": "bpchar", "bool": "boolean", "date": "date", "time": "time",
    "timestamp": "timestamp", "timestamptz": "timestamptz", "uuid": "uuid", "bytea": "bytea",
}
# Types the engine refuses to rely on (KTD7); their values are written as PostgreSQL input text and read back as output text.
UNSUPPORTED = {"json", "jsonb", "interval", "timetz", "int4[]", "int4range", "point"}
TYPE = re.compile(r"(?P<base>[a-z0-9]+(?:\[\])?)(?:\((?P<mod>[0-9]+(?:,[0-9]+)?)\))?(?![\s\S])")


def split(declared):
    """(base, modifier or None) of a declared type such as "numeric(10,2)", or None when it is not a plain type name."""
    match = TYPE.match(declared)
    return (match.group("base"), match.group("mod")) if match else None


def family(base, custom=()):
    if base in SUPPORTED:
        return SUPPORTED[base]
    if base in UNSUPPORTED:
        return "unsupported"
    return "custom" if base in custom else None
