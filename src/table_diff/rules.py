"""The type rules (U6, KTD7): the only place a column's type is classified. Implements docs/comparison-rules.md sections 2
and 3, and is checked against PostgreSQL itself in tests/test_rules_semantics.py."""

from dataclasses import dataclass, field

from table_diff.errors import EngineError

BUILTIN_SCHEMA = "pg_catalog"
FAMILIES = {"int2": "integer", "int4": "integer", "int8": "integer", "numeric": "numeric", "float4": "float", "float8": "float",
            "text": "text", "varchar": "text", "bpchar": "bpchar", "bool": "boolean", "date": "date", "time": "time",
            "timestamp": "timestamp", "timestamptz": "timestamptz", "uuid": "uuid", "bytea": "bytea"}
NUMBER_CLASS = {"integer", "numeric"}
TEXT_TYPES = {"text", "varchar"}
TEXT_FAMILIES = {"text", "bpchar"}           # compared, ordered and grouped under the "C" collation


def family_of(column):
    """The family of a supported column, or None: a type outside the allowlist, or a user type that borrows a built-in name."""
    if column.type_schema != BUILTIN_SCHEMA or column.type_kind != "b":
        return None
    return FAMILIES.get(column.type_name)


def comparable(before, after):
    """Both supported, and the same type, or both integer/numeric, or both text/varchar (R8)."""
    fb, fa = family_of(before), family_of(after)
    if fb is None or fa is None:
        return False
    if before.formatted == after.formatted:
        return True
    if fb in NUMBER_CLASS and fa in NUMBER_CLASS:
        return True
    return before.type_name in TEXT_TYPES and after.type_name in TEXT_TYPES


def mode(before, after):
    """How two comparable columns are compared in SQL: "numeric" (both cast to numeric), "text" (under "C") or "plain"."""
    fb, fa = family_of(before), family_of(after)
    if fb in NUMBER_CLASS and fa in NUMBER_CLASS and before.formatted != after.formatted:
        return "numeric"
    return "text" if fb in TEXT_FAMILIES else "plain"


@dataclass
class Classification:
    key: list
    excluded: list
    one_side: list
    compared: list                                            # [(name, mode)]
    not_compared: list                                        # [(name, code)]
    added: list
    removed: list
    retyped: list                                             # [{"column", "before", "after"}]
    order_changed: bool
    key_modes: dict = field(default_factory=dict)             # key column -> "numeric" | "text" | "plain"


def classify(before, after, key, exclude):
    """Every column of both relations into exactly one value class (key, excluded, one side, not compared, compared),
    and the schema difference. Raises EngineError for a key or an exclusion the relations cannot honour."""
    if not key:
        raise EngineError("key", "empty")
    if len(set(key)) != len(key):
        raise EngineError("key", "duplicate_column")
    names_b = [c.name for c in before.columns]
    names_a = [c.name for c in after.columns]
    key = sorted(key)
    exclude = sorted(set(exclude))
    for name in key:
        cb, ca = before.column(name), after.column(name)
        if cb is None or ca is None:
            raise EngineError("key", "missing_column")
        if family_of(cb) is None or family_of(ca) is None:
            raise EngineError("key", "unsupported_type")
        if not comparable(cb, ca):
            raise EngineError("key", "incomparable_type")
    for name in exclude:
        if name in key:
            raise EngineError("exclude", "key_column")
        if name not in names_b and name not in names_a:
            raise EngineError("exclude", "unknown_column")
    both = [n for n in names_b if n in names_a]
    added = sorted(set(names_a) - set(names_b))
    removed = sorted(set(names_b) - set(names_a))
    retyped = [{"column": n, "before": before.column(n).formatted, "after": after.column(n).formatted}
               for n in sorted(both) if before.column(n).formatted != after.column(n).formatted]
    out = Classification(key=key, excluded=exclude, one_side=[], compared=[], not_compared=[], added=added, removed=removed,
                         retyped=retyped, order_changed=both != [n for n in names_a if n in names_b])
    out.key_modes = {n: mode(before.column(n), after.column(n)) for n in key}
    for name in sorted(set(names_b) | set(names_a)):
        if name in key or name in exclude:
            continue
        cb, ca = before.column(name), after.column(name)
        if cb is None or ca is None:
            out.one_side.append(name)
        elif family_of(cb) is None or family_of(ca) is None:
            out.not_compared.append((name, "unsupported_type"))
        elif not comparable(cb, ca):
            out.not_compared.append((name, "incomparable_retype"))
        else:
            out.compared.append((name, mode(cb, ca)))
    return out
