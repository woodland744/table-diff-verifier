"""docs/comparison-rules.md section 7: every way a read can be narrowed or shifted has a pinned status. A new row, a missing
row or a changed classification fails here until the document and this pin agree. A row that claims a check (prevented,
detected, incomplete) must name its tests as `tests/<file>.py::<test>`, and every name cited anywhere in the section must be a
test function that exists: the pin rewards a test, not the word."""

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "comparison-rules.md"
MARKERS = ("prevented", "detected", "incomplete", "refused by construction", "reasoned", "stated limit")
CHECKS = {"prevented", "detected", "incomplete"}
ROW = re.compile(r"^\| (\d+) \| (.*?) \| (.*) \|$", re.MULTILINE)
CITATION = re.compile(r"`(tests/[A-Za-z0-9_/]+\.py)::([A-Za-z0-9_]+)(?:\[[^`\]]*\])?`")
EXPECTED = {
    1: {"prevented"}, 2: {"detected"}, 3: {"detected"}, 4: {"prevented", "detected"}, 5: {"stated limit"}, 6: {"prevented"},
    7: {"detected"}, 8: {"stated limit"}, 9: {"incomplete"}, 10: {"refused by construction"}, 11: {"prevented"},
    12: {"prevented"}, 13: {"reasoned"}, 14: {"reasoned"}, 15: {"stated limit"}, 16: {"prevented"}, 17: {"incomplete"}, 18: {"prevented"}, 19: {"detected"}, 20: {"incomplete"}, 21: {"prevented"}, 22: {"stated limit"},
}


def section(text):
    return text[text.index("## 7. "):]


def parse(text):
    """{row number: (markers, [(file, test)])}"""
    found = {}
    for number, _, status in ROW.findall(section(text)):
        found[int(number)] = ({m for m in MARKERS if f"**{m}**" in status}, CITATION.findall(status))
    return found


def functions_of(path):
    tree = ast.parse((REPO / path).read_text("utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def problems(text, expected, exists=lambda path, name: name in functions_of(path)):
    found = parse(text)
    wrong = [(n, expected.get(n), found.get(n, (None, None))[0]) for n in sorted(set(expected) | set(found))
             if expected.get(n) != found.get(n, (None, None))[0]]
    uncited = [n for n, (markers, cites) in sorted(found.items()) if markers & CHECKS and not cites]
    missing = sorted({(path, name) for _, cites in found.values() for path, name in cites if not exists(path, name)})
    return wrong, uncited, missing


def test_every_row_of_section_7_has_its_pinned_status_and_every_claimed_check_names_a_test_that_exists():
    assert problems(DOC.read_bytes().decode("utf-8"), EXPECTED) == ([], [], [])


def table(rows):
    return "## 7. x\n\n| # | a | b |\n|---|---|---|\n" + "".join(f"| {n} | cause | {text} |\n" for n, text in rows.items())


def test_a_changed_row_a_missing_row_an_extra_row_an_uncited_check_and_an_invented_test_are_found():
    cite = "`tests/test_a.py::test_real`"
    base = {1: f"**prevented**: {cite}", 2: "**stated limit**"}
    expected = {1: {"prevented"}, 2: {"stated limit"}}
    exists = lambda path, name: (path, name) == ("tests/test_a.py", "test_real")  # noqa: E731
    assert problems(table(base), expected, exists) == ([], [], [])
    assert problems(table({**base, 2: f"**prevented**: {cite}"}), expected, exists) == ([(2, {"stated limit"}, {"prevented"})], [], [])
    assert problems(table({1: base[1]}), expected, exists) == ([(2, {"stated limit"}, None)], [], [])
    assert problems(table({**base, 3: f"**detected**: {cite}"}), expected, exists) == ([(3, None, {"detected"})], [], [])
    assert problems(table({**base, 1: "**prevented**: the test says so"}), expected, exists) == ([], [1], [])
    assert problems(table({**base, 1: "**prevented**: `tests/test_a.py::test_invented`"}), expected, exists) == ([], [], [("tests/test_a.py", "test_invented")])
    assert problems(table({**base, 2: "unclassified"}), expected, exists) == ([(2, {"stated limit"}, set())], [], [])
