"""Convert the vendored streaming phase tables into fixture cases (R18, KTD10): phase 1 against phase 2 of the
`retro-correction` scenario, for the tables whose rows change.

Reads fixtures/streaming/retro-correction.json (vendored by scripts/vendor_fixtures.sh) and writes
fixtures/cases/streaming-retro-correction-*/case.json. The vendored JSON carries typed values but not column types, so the
types below are this converter's declaration (decision 0004): identifiers and labels are text, counts and money are int8,
booking_version and revision are int4, timestamps are timestamptz (the phase files write them in UTC with a Z), dates are date.

Usage: python scripts/convert_streaming.py [--check]    --check regenerates in memory and fails on any difference."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "fixtures" / "streaming" / "retro-correction.json"
CASES = REPO / "fixtures" / "cases"

TABLES = {
    "fct_booking": {
        "case": "streaming-retro-correction-fct-booking", "key": ["booking_id"],
        "columns": [("booking_id", "text"), ("booking_version", "int4"), ("status", "text"), ("amount_minor", "int8"),
                    ("currency", "text"), ("booked_at", "timestamptz"), ("customer_id", "text"), ("property_id", "text"),
                    ("customer_segment", "text"), ("property_region", "text")],
        "covers": ["R18", "AE4"]},
    "mart_booking_daily": {
        "case": "streaming-retro-correction-mart-booking-daily", "key": ["date", "region", "currency"],
        "columns": [("date", "date"), ("region", "text"), ("currency", "text"), ("bookings", "int8"),
                    ("cancelled_bookings", "int8"), ("active_booking_value_minor", "int8")],
        "covers": ["R18"]},
    "dim_property_history": {
        "case": "streaming-retro-correction-dim-property-history", "key": ["natural_key", "revision"],
        "columns": [("natural_key", "text"), ("revision", "int4"), ("valid_from", "timestamptz"), ("valid_to", "timestamptz"),
                    ("is_current", "bool"), ("region", "text")],
        "covers": ["R18"]},
}
BEFORE_PHASE, AFTER_PHASE = 1, 2


def side(relation, spec, rows):
    names = [name for name, _ in spec["columns"]]
    return {"columns": [{"name": n, "type": t} for n, t in spec["columns"]], "relation": relation,
            "rows": [[row[name] for name in names] for row in rows]}


def generate():
    document = json.loads(SOURCE.read_bytes())
    phases = {p["phase"]: p for p in document["phases"]}
    files = {}
    for table, spec in TABLES.items():
        case = {"after": side("after", spec, phases[AFTER_PHASE][table]), "before": side("before", spec, phases[BEFORE_PHASE][table]),
                "case": spec["case"], "covers": spec["covers"], "exclude": [], "key": spec["key"], "kind": "streaming",
                "origin": {"file": "fixtures/streaming/retro-correction.json", "table": table,
                           "before_phase": BEFORE_PHASE, "after_phase": AFTER_PHASE}}
        files[f"{spec['case']}/case.json"] = (json.dumps(case, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
    return files


def main(argv):
    files = generate()
    have = {str(p.relative_to(CASES)): p.read_bytes() for p in sorted(CASES.glob("streaming-*/case.json"))}
    if "--check" in argv:
        problems = sorted(set(files) ^ set(have)) + sorted(k for k in files if k in have and files[k] != have[k])
        for problem in problems:
            print(f"convert_streaming: drift: {problem}", file=sys.stderr)
        print(f"convert_streaming: {'DRIFT' if problems else 'no drift'} ({len(files)} cases)")
        return 1 if problems else 0
    for relative, data in files.items():
        path = CASES / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    print(f"convert_streaming: wrote {len(files)} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
