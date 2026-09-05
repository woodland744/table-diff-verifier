"""The replay (plan KTD10, U5): recompute every case's expected diff from its data, with the standard library alone.

It reads fixtures/cases/<case>/case.json, applies docs/comparison-rules.md with its own typed comparison (int, Decimal,
float, str, datetime instants, UUID, bytes), and compares the result with the hand-written expectation: the line of
tests/expected/matrix.tsv for a matrix case, `expected.json` for any other. It runs in the oracle service, where neither the
engine nor a database exists, so a bug of the engine cannot be shared with it by construction, and a wrong rule fails the
replay or the engine, whichever disagrees with the hand-written expectation.

Usage: python replay.py [--expected DIR] [--cases DIR]   (defaults: the oracle container's mounts)
Prints one line per problem (the case and the field, never a value) and exits 1 on any."""

import csv
import datetime
import decimal
import json
import math
import os
import sys
import uuid

HEX_DIGITS = set("0123456789abcdef")
# How PostgreSQL prints a declared type (format_type): the schema difference of a retype is a difference of these strings.
FORMATS = {"int2": "smallint", "int4": "integer", "int8": "bigint", "float4": "real", "float8": "double precision",
           "text": "text", "bool": "boolean", "date": "date", "time": "time without time zone",
           "timestamp": "timestamp without time zone", "timestamptz": "timestamp with time zone", "uuid": "uuid",
           "bytea": "bytea", "timetz": "time with time zone", "int4[]": "integer[]"}
FAMILIES = {"int2": "integer", "int4": "integer", "int8": "integer", "numeric": "numeric", "float4": "float", "float8": "float",
            "text": "text", "varchar": "text", "char": "bpchar", "bool": "boolean", "date": "date", "time": "time",
            "timestamp": "timestamp", "timestamptz": "timestamptz", "uuid": "uuid", "bytea": "bytea"}
NUMBER_CLASS = {"integer", "numeric"}
CAP = 20
RECORD_SECTIONS = ("outcome", "exit", "complete", "timed_out", "key", "excluded", "schema", "columns", "rows", "changed",
                   "not_compared", "examples")


def load(path):
    def reject_float_constants(name):
        raise ValueError(name)

    with open(path, "rb") as handle:
        return json.loads(handle.read().decode("utf-8"), parse_constant=reject_float_constants)


def parse_type(declared):
    """(base name, modifier or None, family) of a declared type; custom (enum, domain) and unsupported types have no family."""
    modifier = None
    base = declared
    if "(" in declared:
        base, _, rest = declared.partition("(")
        modifier = rest.rstrip(")")
    return base, modifier, FAMILIES.get(base)


def printed(declared):
    base, modifier, _ = parse_type(declared)
    named = {"numeric": "numeric", "varchar": "character varying", "char": "character"}.get(base) or FORMATS.get(base, declared)
    return f"{named}({modifier})" if modifier is not None and base in ("numeric", "varchar", "char") else named if base in FORMATS or base in ("numeric", "varchar", "char") else declared


def decode(family, modifier, value):
    if value is None:
        return None
    if family == "integer":
        return int(value)
    if family == "numeric":
        return decimal.Decimal(value)
    if family == "float":
        if isinstance(value, dict):
            return {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf, "-0": -0.0}[value["float"]]
        return float(value)
    if family in ("text", "bpchar", "boolean"):
        return value
    if family == "date":
        return datetime.date.fromisoformat(value)
    if family == "time":
        return datetime.time.fromisoformat(value)
    if family in ("timestamp", "timestamptz"):
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if family == "uuid":
        return uuid.UUID(value)
    if family == "bytea":
        return bytes.fromhex(value["hex"])
    return value


def canon(family, value):
    """A hashable form such that two values are equal exactly when their canonical forms are (docs/comparison-rules.md 2)."""
    if value is None:
        return None
    if family in NUMBER_CLASS:
        number = decimal.Decimal(value)
        return ("nan",) if number.is_nan() else number
    if family == "float":
        return ("nan",) if math.isnan(value) else value + 0.0          # -0.0 + 0.0 is 0.0: they are equal
    if family == "bpchar":
        return value.rstrip(" ")
    return value


def order_key(family, value):
    """The sort key of the "C" collation order: bytes for text, numbers in order, NaN greatest, NULL last (section 6)."""
    if value is None:
        return (1, 0)
    if family in NUMBER_CLASS:
        number = decimal.Decimal(value)
        return (0, (1, 0) if number.is_nan() else (0, number))
    if family == "float":
        return (0, (1, 0) if math.isnan(value) else (0, value))
    if family == "text":
        return (0, value.encode("utf-8"))
    if family == "bpchar":
        return (0, value.rstrip(" ").encode("utf-8"))
    if family == "uuid":
        return (0, value.int)
    return (0, value)


def trimmed(fraction_text):
    return fraction_text.rstrip("0").rstrip(".") if "." in fraction_text else fraction_text


def render(family, value):
    """PostgreSQL's text output of a value under UTC, ISO dates, extra_float_digits 1 and hex bytea (R14)."""
    if value is None:
        return None
    if family in ("integer", "text"):
        return str(value)
    if family == "bpchar":
        return value
    if family == "numeric":
        return str(value)
    if family == "float":
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return "-0" if value == 0 and math.copysign(1, value) < 0 else repr(value)
    if family == "boolean":
        return "t" if value else "f"
    if family == "date":
        return value.isoformat()
    if family == "time":
        return trimmed(value.isoformat())
    if family == "timestamp":
        return trimmed(value.isoformat(sep=" "))
    if family == "timestamptz":
        return trimmed(value.astimezone(datetime.timezone.utc).replace(tzinfo=None).isoformat(sep=" ")) + "+00"
    if family == "uuid":
        return str(value)
    if family == "bytea":
        return "\\x" + value.hex()
    raise ValueError("a key of this type cannot be rendered")


def side_columns(side):
    out = []
    for column in side["columns"]:
        base, modifier, family = parse_type(column["type"])
        out.append({"name": column["name"], "declared": column["type"], "printed": printed(column["type"]), "family": family,
                    "modifier": modifier})
    return out


def comparable(before, after):
    """Both supported, and either the same printed type, or both in {int, numeric} or both in {text, varchar}."""
    if before["family"] is None or after["family"] is None:
        return False
    if before["printed"] == after["printed"]:
        return True
    if before["family"] in NUMBER_CLASS and after["family"] in NUMBER_CLASS:
        return True
    return before["declared"].split("(")[0] in ("text", "varchar") and after["declared"].split("(")[0] in ("text", "varchar")


def replay(case):
    before_side, after_side = case["before"], case["after"]
    bcols, acols = side_columns(before_side), side_columns(after_side)
    bmap, amap = {c["name"]: c for c in bcols}, {c["name"]: c for c in acols}
    key = sorted(case["key"])
    excluded = sorted(case.get("exclude") or [])
    both = [c["name"] for c in bcols if c["name"] in amap]
    added = sorted(set(amap) - set(bmap))
    removed = sorted(set(bmap) - set(amap))
    retyped = [{"column": n, "before": bmap[n]["printed"], "after": amap[n]["printed"]} for n in sorted(both)
               if bmap[n]["printed"] != amap[n]["printed"]]
    order_changed = both != [c["name"] for c in acols if c["name"] in bmap]

    classes = {"key": [], "compared": [], "excluded": [], "one_side": [], "not_compared": []}
    not_compared = []
    for name in sorted(set(bmap) | set(amap)):
        if name in key:
            classes["key"].append(name)
        elif name in excluded:
            classes["excluded"].append(name)
        elif name not in bmap or name not in amap:
            classes["one_side"].append(name)
        elif bmap[name]["family"] is None or amap[name]["family"] is None:
            classes["not_compared"].append(name)
            not_compared.append({"code": "unsupported_type", "column": name})
        elif not comparable(bmap[name], amap[name]):
            classes["not_compared"].append(name)
            not_compared.append({"code": "incomparable_retype", "column": name})
        else:
            classes["compared"].append(name)

    def rows_of(side, cols):
        index = {c["name"]: i for i, c in enumerate(cols)}
        out = []
        for raw in side["rows"]:
            out.append({n: decode(cols[index[n]]["family"], cols[index[n]]["modifier"], raw[index[n]]) for n in index})
        return out

    brows, arows = rows_of(before_side, bcols), rows_of(after_side, acols)
    kf = {n: bmap[n]["family"] for n in key}

    def key_of(row, family_of):
        return tuple(canon(family_of[n], row[n]) for n in key)

    def split(rows):
        nulls, groups = [], {}
        for row in rows:
            if any(row[n] is None for n in key):
                nulls.append(row)
            else:
                groups.setdefault(key_of(row, kf), []).append(row)
        return nulls, groups

    bnull, bgroups = split(brows)
    anull, agroups = split(arows)
    bdup = {k for k, g in bgroups.items() if len(g) > 1}
    adup = {k for k, g in agroups.items() if len(g) > 1}
    bclean = {k: g[0] for k, g in bgroups.items() if len(g) == 1}
    aclean = {k: g[0] for k, g in agroups.items() if len(g) == 1}
    paired = sorted(set(bclean) & set(aclean))
    only_before = [k for k in bclean if k not in aclean and k not in adup]
    only_after = [k for k in aclean if k not in bclean and k not in bdup]
    withheld_before = [k for k in bclean if k in adup]
    withheld_after = [k for k in aclean if k in bdup]

    def differs(name, left, right):
        family = bmap[name]["family"]
        return canon(family if family != "integer" or amap[name]["family"] == "integer" else "numeric", left) != \
            canon(family if family != "integer" or amap[name]["family"] == "integer" else "numeric", right)

    changed_keys = {n: [] for n in classes["compared"]}
    changed_rows = 0
    for k in paired:
        any_change = False
        for n in classes["compared"]:
            left, right = bclean[k][n], aclean[k][n]
            fam_l, fam_r = bmap[n]["family"], amap[n]["family"]
            if fam_l in NUMBER_CLASS and fam_r in NUMBER_CLASS:
                fam_l = fam_r = "numeric"
            if canon(fam_l, left) != canon(fam_r, right):
                changed_keys[n].append(k)
                any_change = True
        changed_rows += any_change

    def ordered(keys, rows_for):
        return sorted(keys, key=lambda k: tuple(order_key(kf[n], rows_for[k][n]) for n in key))

    def rendered(keys, rows_for):
        return [[render(kf[n], rows_for[k][n]) for n in key] for k in keys[:CAP]]

    null_examples = {}
    for row in bnull:
        null_examples.setdefault(tuple(canon(kf[n], row[n]) for n in key), row)
    anull_examples = {}
    for row in anull:
        anull_examples.setdefault(tuple(canon(kf[n], row[n]) for n in key), row)

    def examples_for(rows_by_canon):
        keys = sorted(rows_by_canon, key=lambda k: tuple(order_key(kf[n], rows_by_canon[k][n]) for n in key))
        return [[render(kf[n], rows_by_canon[k][n]) for n in key] for k in keys[:CAP]]

    if bnull:
        not_compared.append({"code": "null_key", "side": "before"})
    if anull:
        not_compared.append({"code": "null_key", "side": "after"})
    if bdup:
        not_compared.append({"code": "duplicate_key", "side": "before"})
    if adup:
        not_compared.append({"code": "duplicate_key", "side": "after"})
    not_compared.sort(key=lambda item: (item["code"], item.get("column") or item["side"]))

    different = bool(added or removed or retyped or only_before or only_after or any(changed_keys.values()))
    outcome, code = ("different", 1) if different else (("incomplete", 2) if not_compared else ("identical", 0))
    return {
        "outcome": outcome, "exit": code, "complete": not not_compared, "timed_out": False, "key": key, "excluded": excluded,
        "schema": {"added": added, "removed": removed, "retyped": retyped, "order_changed": order_changed},
        "columns": classes,
        "rows": {"before": len(brows), "after": len(arows), "paired": len(paired), "only_before": len(only_before),
                 "only_after": len(only_after), "unchanged": len(paired) - changed_rows, "changed": changed_rows,
                 "duplicate_keys": {"before": len(bdup), "after": len(adup)},
                 "duplicate_rows": {"before": sum(len(bgroups[k]) for k in bdup), "after": sum(len(agroups[k]) for k in adup)},
                 "withheld_by_other_side": {"before": len(withheld_before), "after": len(withheld_after)},
                 "null_key_rows": {"before": len(bnull), "after": len(anull)}},
        "changed": {n: len(changed_keys[n]) for n in classes["compared"]},
        "not_compared": not_compared,
        "examples": {
            "only_before": rendered(ordered(only_before, bclean), bclean), "only_after": rendered(ordered(only_after, aclean), aclean),
            "duplicate_before": rendered(ordered(list(bdup), {k: bgroups[k][0] for k in bdup}), {k: bgroups[k][0] for k in bdup}),
            "duplicate_after": rendered(ordered(list(adup), {k: agroups[k][0] for k in adup}), {k: agroups[k][0] for k in adup}),
            "null_key_before": examples_for(null_examples), "null_key_after": examples_for(anull_examples),
            "changed": {n: rendered(ordered(changed_keys[n], bclean), bclean) for n in classes["compared"]},
        },
    }


def tsv_line(record):
    """The fields of tests/expected/matrix.tsv that a record determines, as the strings the file holds."""
    rows = record["rows"]
    pair = lambda name: (str(rows[name]["before"]), str(rows[name]["after"]))  # noqa: E731
    dup_k, dup_r, held, null = pair("duplicate_keys"), pair("duplicate_rows"), pair("withheld_by_other_side"), pair("null_key_rows")
    schema = record["schema"]
    return {
        "outcome": record["outcome"], "exit": str(record["exit"]), "complete": "true" if record["complete"] else "false",
        "rows_before": str(rows["before"]), "rows_after": str(rows["after"]), "paired": str(rows["paired"]),
        "only_before": str(rows["only_before"]), "only_after": str(rows["only_after"]),
        "dup_keys_before": dup_k[0], "dup_keys_after": dup_k[1], "dup_rows_before": dup_r[0], "dup_rows_after": dup_r[1],
        "withheld_before": held[0], "withheld_after": held[1], "null_before": null[0], "null_after": null[1],
        "unchanged": str(rows["unchanged"]), "changed_rows": str(rows["changed"]),
        "columns": ",".join(f"{n}={c}" for n, c in sorted(record["changed"].items())),
        "schema_added": ",".join(schema["added"]), "schema_removed": ",".join(schema["removed"]),
        "schema_retyped": ",".join(f"{r['column']}:{r['before']}>{r['after']}" for r in schema["retyped"]),
        "order_changed": "true" if schema["order_changed"] else "false",
        "not_compared": ",".join(f"{i['code']}:{i.get('column') or i['side']}" for i in record["not_compared"]),
        "excluded": ",".join(record["excluded"]),
    }


def differences(name, record, expected):
    """One short statement per field that differs: the case and the field, never a value."""
    return [f"{name}: {field} differs" for field in expected if expected[field] != record.get(field)] if isinstance(expected, dict) \
        else [f"{name}: expectation is not a record"]


def run(expected_dir, cases_dir):
    """(problems, number of cases) over every case directory."""
    with open(os.path.join(expected_dir, "matrix.tsv"), "rb") as handle:
        lines = handle.read().decode("utf-8").split("\n")
    table = {row["case"]: row for row in csv.DictReader([l for l in lines if l], delimiter="\t")}
    problems, count, seen = [], 0, set()
    for name in sorted(os.listdir(cases_dir)):
        folder = os.path.join(cases_dir, name)
        if not os.path.isdir(folder):
            continue
        count += 1
        if not os.path.exists(os.path.join(folder, "case.json")):
            problems.append(f"{name}: has no case.json")
            continue
        record = replay(load(os.path.join(folder, "case.json")))
        expected_path = os.path.join(folder, "expected.json")
        if name in table:
            seen.add(name)
            wanted = table[name]
            got = tsv_line(record)
            problems += [f"{name}: {field} differs" for field in got if got[field] != wanted[field]]
            if os.path.exists(expected_path):
                problems.append(f"{name}: has both a matrix line and an expected.json")
        elif os.path.exists(expected_path):
            problems += differences(name, record, load(expected_path)["result"])
        else:
            problems.append(f"{name}: has no expectation")
    problems += [f"{name}: matrix line without a case" for name in sorted(set(table) - seen)]
    return problems, count


def main(argv):
    expected, cases = "/oracle/expected", "/oracle/cases"
    for i, arg in enumerate(argv):
        if arg == "--expected":
            expected = argv[i + 1]
        elif arg == "--cases":
            cases = argv[i + 1]
    problems, count = run(expected, cases)
    for problem in problems:
        print(problem)
    print(f"replay: {count} cases, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
