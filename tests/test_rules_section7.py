"""docs/comparison-rules.md section 7: every way a read can be narrowed or shifted has a pinned status. A new row, a missing
row or a changed classification fails here until the document and this pin agree; a row that claims to be prevented or
detected must point at a test. `complete` is only as strong as this table: a row left as a stated limit is a case the tool
does not check and the README must say so."""

import re
from pathlib import Path

DOC = Path(__file__).resolve().parents[1] / "docs" / "comparison-rules.md"
MARKERS = ("prevented", "detected", "refused by construction", "stated limit")
ROW = re.compile(r"^\| (\d+) \| (.*?) \| (.*) \|$", re.MULTILINE)
EXPECTED = {
    1: {"prevented"}, 2: {"prevented"}, 3: {"prevented", "detected"}, 4: {"detected"}, 5: {"detected", "stated limit"},
    6: {"prevented"}, 7: {"detected"}, 8: {"stated limit"}, 9: {"stated limit"}, 10: {"prevented", "detected"},
    11: {"refused by construction", "stated limit"}, 12: {"prevented"}, 13: {"stated limit"}, 14: {"stated limit"},
    15: {"stated limit"},
}


def section(text):
    start = text.index("## 7. ")
    return text[start:]


def classes(text):
    """{row number: (set of bold status markers, whether the row mentions a test)}"""
    found = {}
    for number, _, status in ROW.findall(section(text)):
        found[int(number)] = ({m for m in MARKERS if f"**{m}**" in status}, "test" in status)
    return found


def problems(text, expected):
    found = classes(text)
    wrong = [(n, expected.get(n), found.get(n, (None, None))[0]) for n in sorted(set(expected) | set(found))
             if expected.get(n) != found.get(n, (None, None))[0]]
    untested = [n for n, (markers, tested) in sorted(found.items()) if markers & {"prevented", "detected"} and not tested]
    return wrong, untested


def test_every_row_of_section_7_has_its_pinned_status_and_names_a_test_when_it_claims_a_check():
    assert problems(DOC.read_bytes().decode("utf-8"), EXPECTED) == ([], [])


def table(rows):
    return "## 7. x\n\n| # | a | b |\n|---|---|---|\n" + "".join(f"| {n} | cause | {text} |\n" for n, text in rows.items())


def test_a_changed_row_a_missing_row_an_extra_row_and_an_untested_claim_are_found():
    base = {1: "**prevented**: the test", 2: "**stated limit**"}
    expected = {1: {"prevented"}, 2: {"stated limit"}}
    assert problems(table(base), expected) == ([], [])
    assert problems(table({**base, 2: "**prevented**: a test"}), expected) == ([(2, {"stated limit"}, {"prevented"})], [])
    assert problems(table({1: base[1]}), expected) == ([(2, {"stated limit"}, None)], [])
    assert problems(table({**base, 3: "**detected**: a test"}), expected) == ([(3, None, {"detected"})], [])
    assert problems(table({**base, 1: "**prevented**: nothing named"}), expected) == ([], [1])
    assert problems(table({**base, 2: "unclassified"}), expected) == ([(2, {"stated limit"}, set())], [])
