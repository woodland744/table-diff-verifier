"""docs/evidence/m3.md: every exit-check row's status is pinned (a control in each direction)."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "evidence" / "m3.md"
ROW = re.compile(r"^\| (\d+) \| .*? \| \*\*(passed|failed|pending)\*\*", re.MULTILINE)
EXPECTED = {**{n: "passed" for n in range(1, 16)}, 16: "pending", 17: "pending"}   # 16 and 17 are flipped by the commits that record them


def statuses(text):
    return {int(number): status for number, status in ROW.findall(text)}


def mismatches(text, expected):
    """(row, expected, found) for every row whose status differs, is missing or is not expected."""
    found = statuses(text)
    return sorted((n, expected.get(n), found.get(n)) for n in set(expected) | set(found)
                  if expected.get(n) != found.get(n))


def test_every_row_of_the_exit_check_table_has_its_pinned_status():
    assert mismatches(DOC.read_bytes().decode("utf-8"), EXPECTED) == []


def table(rows):
    return "".join(f"| {n} | check {n} | **{status}** (note) | file |\n" for n, status in rows.items())


SAMPLE = {1: "passed", 2: "pending", 3: "failed"}


def test_a_row_that_flips_either_way_a_missing_and_an_extra_row_are_found():
    assert mismatches(table(SAMPLE), SAMPLE) == []
    assert mismatches(table({**SAMPLE, 1: "failed"}), SAMPLE) == [(1, "passed", "failed")]
    assert mismatches(table({**SAMPLE, 2: "passed"}), SAMPLE) == [(2, "pending", "passed")]
    assert mismatches(table({1: "passed", 2: "pending"}), SAMPLE) == [(3, "failed", None)]
    assert mismatches(table({**SAMPLE, 4: "passed"}), SAMPLE) == [(4, None, "passed")]
