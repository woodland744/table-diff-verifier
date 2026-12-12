"""The report (U8, R10, R14, R20; KTD9): the engine's record plus what the command line declared, as a versioned JSON document
and as human text, both escaped, both from the one dict.

Nothing here reads the database or the clock, so the same record gives the same bytes. Values and keys arrive as PostgreSQL's text
output under the engine's fixed settings. The human text and the JSON escape every character of the categories C* and Z* except the
space (`escape`); the JSON writer also escapes DEL, which `json` leaves raw. Non-key values are in a report only when `show_values`
is true, and an error report holds a role and a code, never a value (docs/report-format.md)."""

import json
import unicodedata
from pathlib import Path

import jsonschema

from table_diff import __version__

DIFF_VERSION = 1
SCHEMA = json.loads((Path(__file__).parent / "schemas" / "report.v1.json").read_bytes())

# The code table: every (role, code) the command can report. The message is fixed: it never contains a value (R20).
ERROR_CODES = {
    ("before", "relation_not_found"): "the before relation does not exist or the role cannot see it",
    ("after", "relation_not_found"): "the after relation does not exist or the role cannot see it",
    ("before", "missing_schema"): "the before relation must be written schema.relation",
    ("after", "missing_schema"): "the after relation must be written schema.relation",
    ("before", "too_many_parts"): "the before relation has more than two name parts",
    ("after", "too_many_parts"): "the after relation has more than two name parts",
    ("before", "empty_name"): "the before relation has an empty name",
    ("after", "empty_name"): "the after relation has an empty name",
    ("before", "too_long"): "a name of the before relation is longer than 63 bytes",
    ("after", "too_long"): "a name of the after relation is longer than 63 bytes",
    ("before", "nul_character"): "the before relation contains a NUL character",
    ("after", "nul_character"): "the after relation contains a NUL character",
    ("before", "bad_character"): "the before relation contains a character that is not allowed",
    ("after", "bad_character"): "the after relation contains a character that is not allowed",
    ("before", "unbalanced_quote"): "the before relation has an unbalanced double quote",
    ("after", "unbalanced_quote"): "the after relation has an unbalanced double quote",
    ("key", "empty"): "no key column was declared",
    ("key", "duplicate_column"): "a key column is declared twice",
    ("key", "missing_column"): "a key column is not in both relations",
    ("key", "unsupported_type"): "a key column has a type that is not compared",
    ("key", "incomparable_type"): "a key column has types that cannot be compared with each other",
    ("key", "empty_name"): "a key column name is empty",
    ("key", "too_long"): "a key column name is longer than 63 bytes",
    ("key", "nul_character"): "a key column name contains a NUL character",
    ("key", "bad_character"): "a key column name contains a character that is not allowed",
    ("key", "unbalanced_quote"): "a key column name has an unbalanced double quote",
    ("exclude", "key_column"): "an excluded column is a key column",
    ("exclude", "unknown_column"): "an excluded column is in neither relation",
    ("exclude", "too_many_parts"): "an excluded column name has more than one part",
    ("exclude", "empty_name"): "an excluded column name is empty",
    ("exclude", "too_long"): "an excluded column name is longer than 63 bytes",
    ("exclude", "nul_character"): "an excluded column name contains a NUL character",
    ("exclude", "bad_character"): "an excluded column name contains a character that is not allowed",
    ("exclude", "unbalanced_quote"): "an excluded column name has an unbalanced double quote",
    ("usage", "usage_error"): "the command line is not valid (see --help)",
    ("connection", "connection_failed"): "the database could not be reached or refused the role",
    ("connection", "autocommit_required"): "the connection was not in autocommit mode",
    ("database", "permission_denied"): "the role may not read a relation it needs",
    ("database", "row_security"): "row-level security would filter what the role reads",
    ("database", "database_error"): "the database reported an error",
    ("engine", "partition_mismatch"): "the counts did not add up to the totals",
    ("output", "write_failed"): "the report could not be written",
    ("internal", "internal_error"): "an unexpected error stopped the run",
    ("internal", "interrupted"): "the run was interrupted",
}
KINDS = ("only_before", "only_after", "duplicate_before", "duplicate_after", "null_key_before", "null_key_after")
COUNT_OF = {"only_before": lambda r: r["only_before"], "only_after": lambda r: r["only_after"],
            "duplicate_before": lambda r: r["duplicate_keys"]["before"], "duplicate_after": lambda r: r["duplicate_keys"]["after"],
            "null_key_before": lambda r: r["null_key_rows"]["before"], "null_key_after": lambda r: r["null_key_rows"]["after"]}


def message(role, code):
    return ERROR_CODES.get((role, code), ERROR_CODES[("internal", "internal_error")])


def escape(text):
    """`text` with every character of the categories C* (control, format, surrogate, private use, unassigned) and Z* (separators)
    except the space written as \\uXXXX or \\UXXXXXXXX, and the backslash doubled, so the result reads back unambiguously."""
    out = []
    for char in text:
        if char == "\\":
            out.append("\\\\")
        elif char != " " and unicodedata.category(char)[0] in "CZ":
            out.append(f"\\u{ord(char):04x}" if ord(char) < 0x10000 else f"\\U{ord(char):08x}")
        else:
            out.append(char)
    return "".join(out)


def build(record, before, after, key, exclude, show_values, cap):
    """The report of a comparison record. `before` and `after` are (schema, relation); `key` and `exclude` are what the command
    line declared (used when the record has no schema because the run ended before it was read)."""
    examples = record["examples"]
    if examples is not None and not show_values:
        examples = {k: v for k, v in examples.items() if k != "changed_values"}
    examples, null_key_cut = trim_null_key_examples(record["rows"], examples, cap)
    built = {
        "diff_version": DIFF_VERSION, "tool_version": __version__, "outcome": record["outcome"], "exit_code": record["exit"],
        "complete": record["complete"], "timed_out": record["timed_out"], "values_shown": bool(show_values),
        "before": {"schema": before[0], "relation": before[1]}, "after": {"schema": after[0], "relation": after[1]},
        "key": record["key"] if record["key"] is not None else sorted(key),
        "excluded": record["excluded"] if record["excluded"] is not None else sorted(set(exclude)),
        "schema": record["schema"], "columns": record["columns"], "rows": record["rows"], "changed": record["changed"],
        "not_compared": record["not_compared"], "examples": examples,
        "notices": truncation_notices(record["rows"], record["changed"], examples, null_key_cut),
    }
    validate(built)
    return built


def trim_null_key_examples(rows, examples, cap):
    """(examples, the null-key kinds the cap cut). The count of a null-key kind is of rows, but its list holds distinct key tuples, so
    a short list proves nothing. The engine reads one tuple more than the cap for these kinds: a list over the cap was cut, and is
    trimmed here; with a cap of 0 nothing is read, so any null-key row means a cut."""
    if rows is None or examples is None:
        return examples, set()
    trimmed, cut = dict(examples), set()
    for kind in ("null_key_before", "null_key_after"):
        if len(examples[kind]) > cap or (cap == 0 and COUNT_OF[kind](rows) > 0):
            cut.add(kind)
            trimmed[kind] = examples[kind][:cap]
    return trimmed, cut


def truncation_notices(rows, changed, examples, null_key_cut=frozenset()):
    """One notice for each list of examples shorter than the count it samples: the cap cut it (`--max-examples 0` cuts all)."""
    if rows is None or examples is None:
        return []
    notices = [{"code": "examples_truncated", "kind": kind} for kind in KINDS
               if (kind in null_key_cut if kind.startswith("null_key") else len(examples[kind]) < COUNT_OF[kind](rows))]
    notices += [{"code": "examples_truncated", "kind": "changed", "column": column}
                for column, count in sorted(changed.items()) if len(examples["changed"].get(column, [])) < count]
    return notices


def error_report(role, code, exception_type=None):
    error = {"role": role, "code": code}
    if exception_type is not None:
        error["exception_type"] = exception_type
    built = {"diff_version": DIFF_VERSION, "tool_version": __version__, "outcome": "error", "exit_code": 3, "complete": False, "error": error}
    validate(built)
    return built


def validate(built):
    jsonschema.validate(built, SCHEMA, cls=jsonschema.Draft202012Validator)


def render_json(built):
    """Sorted keys, ASCII only, one line. `json` escapes everything outside printable ASCII except DEL, which is added here."""
    return json.dumps(built, sort_keys=True, ensure_ascii=True, separators=(", ", ": ")).replace("\x7f", "\\u007f") + "\n"


# --- human text ----------------------------------------------------------------------------------------------------------------

def q(text):
    return '"' + escape(text).replace('"', '\\"') + '"'


def shown(value):
    return "NULL" if value is None else q(value)


def key_text(values):
    return "(" + ", ".join(shown(v) for v in values) + ")"


def names(items):
    return ", ".join(q(n) for n in items) if items else "none"


def render_human(built):
    if built["outcome"] == "error":
        error = built["error"]
        return f"table-diff {built['tool_version']}: error (exit 3)\n  {error['role']}: {error['code']}: {message(error['role'], error['code'])}\n"
    lines = [f"table-diff {built['tool_version']}: {built['outcome']} (exit {built['exit_code']}), "
             f"{'complete' if built['complete'] else 'not complete'}"]
    lines.append(f"before: {q(built['before']['schema'])}.{q(built['before']['relation'])}")
    lines.append(f"after: {q(built['after']['schema'])}.{q(built['after']['relation'])}")
    lines.append(f"key: {names(built['key'])}")
    lines.append(f"excluded by request: {names(built['excluded'])}")
    lines.append("values: " + ("shown (--show-values)" if built["values_shown"] else "hidden (keys are shown; --show-values adds before and after values)"))
    if built["timed_out"]:
        lines.append("the time limit was reached")
    schema = built["schema"]
    if schema is None:
        lines.append("schema: not read")
    else:
        lines.append("schema:")
        lines.append(f"  added columns: {names(schema['added'])}")
        lines.append(f"  removed columns: {names(schema['removed'])}")
        lines.append("  retyped columns: " + (", ".join(f"{q(r['column'])} {escape(r['before'])} -> {escape(r['after'])}" for r in schema["retyped"]) or "none"))
        lines.append(f"  column order changed: {'yes' if schema['order_changed'] else 'no'}")
    rows = built["rows"]
    if rows is None:
        lines.append("rows: not computed")
    else:
        lines.append(f"rows: before {rows['before']}, after {rows['after']}, in both {rows['paired']} "
                     f"(unchanged {rows['unchanged']}, changed {rows['changed']})")
        lines.append(f"  only before: {rows['only_before']}")
        lines.append(f"  only after: {rows['only_after']}")
        for what, field in (("duplicate keys", "duplicate_keys"), ("duplicate rows", "duplicate_rows"), ("null-key rows", "null_key_rows"),
                            ("rows withheld by the other side", "withheld_by_other_side")):
            lines.append(f"  {what}: before {rows[field]['before']}, after {rows[field]['after']}")
        lines.append("changed values per column: " + (", ".join(f"{q(c)} {n}" for c, n in sorted(built["changed"].items())) or "none"))
    lines.append("not compared:")
    if not built["not_compared"]:
        lines.append("  nothing")
    for item in built["not_compared"]:
        detail = "".join(f" {field} {q(item[field])}" if field == "column" else f" {field} {escape(item[field])}"
                         for field in ("column", "side", "class") if field in item)
        lines.append(f"  {item['code']}{detail}")
    examples = built["examples"]
    if examples is None:
        lines.append("examples: not computed")
    else:
        lines.append("examples (key order, as PostgreSQL prints them):")
        for kind in KINDS:
            lines.append(f"  {kind.replace('_', ' ')}: " + (" ".join(key_text(k) for k in examples[kind]) or "none"))
        for column, keys in sorted(examples["changed"].items()):
            lines.append(f"  changed {q(column)}: " + (" ".join(key_text(k) for k in keys) or "none"))
        for column, entries in sorted(examples.get("changed_values", {}).items()):
            for entry in entries:
                lines.append(f"  value {q(column)} {key_text(entry['key'])}: {shown(entry['before'])} -> {shown(entry['after'])}")
    for notice in built["notices"]:
        where = notice["kind"].replace("_", " ") + (f" {q(notice['column'])}" if "column" in notice else "")
        lines.append(f"notice: the list of examples for {where} was cut at the cap; the count above is exact (examples_truncated)")
    return "\n".join(lines) + "\n"
