"""U9, Definition of Done: docs/release-checklist.md maps every requirement (R1-R21) and acceptance example (AE1-AE9) to named tests,
and every row's exact status is pinned, with a control in each direction. Every named test and file must exist; a gate row (G) cites a
row of docs/evidence/m3.md and has the same status there."""

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "release-checklist.md"
EVIDENCE = REPO / "docs" / "evidence" / "m3.md"
ROW = re.compile(r"^\| (R\d+|AE\d+|G\d+) \| (.+?) \| (.+?) \| \*\*(passed|failed|pending)\*\* \|$", re.MULTILINE)
EVIDENCE_ROW = re.compile(r"^\| (\d+) \| .*? \| \*\*(passed|failed|pending)\*\*", re.MULTILINE)
NODE = re.compile(r"`(tests/[A-Za-z0-9_/]+\.py)::([A-Za-z0-9_]+)(?:\[[^`\]]*\])?`")
PATH = re.compile(r"`((?:tests|scripts|docs|oracle|src|fixtures)/[A-Za-z0-9_./-]+)`")
GATE_ROW = re.compile(r"`docs/evidence/m3\.md` row (\d+)")
ALL = {**{f"R{n}": "pending" for n in range(1, 22)}, **{f"AE{n}": "pending" for n in range(1, 10)}, **{f"G{n}": "pending" for n in range(1, 13)}}
EXPECTED = {**{i: "passed" for i in ALL if i not in ("G9", "G10", "G11", "G12")}, **{f"G{n}": "pending" for n in range(9, 13)}}   # G9 to G12 wait for the release reviewer and the team lead


def rows(text):
    return {r[0]: (r[1], r[2], r[3]) for r in ROW.findall(text)}


def mismatches(text, expected):
    found = {i: status for i, (_, _, status) in rows(text).items()}
    return sorted((i, expected.get(i), found.get(i)) for i in set(expected) | set(found) if expected.get(i) != found.get(i))


def defined_functions(path):
    return {n.name for n in ast.walk(ast.parse((REPO / path).read_bytes())) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_every_row_has_its_pinned_status():
    assert mismatches(DOC.read_bytes().decode("utf-8"), EXPECTED) == []


def test_every_requirement_and_every_acceptance_example_is_mapped_to_at_least_one_named_test():
    found = rows(DOC.read_bytes().decode("utf-8"))
    for identifier in [f"R{n}" for n in range(1, 22)] + [f"AE{n}" for n in range(1, 10)]:
        assert identifier in found, identifier
        proof = found[identifier][1]
        assert NODE.search(proof) or "tests/" in proof or "scripts/" in proof, (identifier, proof)
    assert [i for i in found if i not in ALL] == []


def test_every_named_test_and_file_exists():
    text = DOC.read_bytes().decode("utf-8")
    nodes = NODE.findall(text)
    assert len(nodes) >= 60
    for path, name in nodes:
        assert (REPO / path).is_file(), path
        assert name in defined_functions(path), (path, name)
    for path in PATH.findall(text):
        assert (REPO / path.split("::")[0]).exists(), path


def test_a_gate_row_has_the_status_of_the_evidence_row_it_cites():
    if not EVIDENCE.is_file():
        return
    evidence = {int(n): s for n, s in EVIDENCE_ROW.findall(EVIDENCE.read_bytes().decode("utf-8"))}
    cited = 0
    for identifier, (_, proof, status) in rows(DOC.read_bytes().decode("utf-8")).items():
        match = GATE_ROW.search(proof)
        if identifier.startswith("G") and match:
            cited += 1
            assert evidence[int(match.group(1))] == status, (identifier, evidence[int(match.group(1))], status)
    assert cited == 8


def table(items):
    return "".join(f"| {i} | requirement | `tests/test_x.py::test_y` | **{s}** |\n" for i, s in items.items())


SAMPLE = {"R1": "passed", "AE1": "pending", "G1": "failed"}


def test_the_pin_flips_either_way_and_finds_a_missing_and_an_extra_row():
    assert mismatches(table(SAMPLE), SAMPLE) == []
    assert mismatches(table({**SAMPLE, "R1": "failed"}), SAMPLE) == [("R1", "passed", "failed")]
    assert mismatches(table({**SAMPLE, "AE1": "passed"}), SAMPLE) == [("AE1", "pending", "passed")]
    assert mismatches(table({"R1": "passed", "AE1": "pending"}), SAMPLE) == [("G1", "failed", None)]
    assert mismatches(table({**SAMPLE, "R2": "passed"}), SAMPLE) == [("R2", None, "passed")]


def test_a_named_test_that_does_not_exist_is_found():
    assert "test_that_is_not_there" not in defined_functions("tests/test_release_checklist.py")
    assert "test_every_row_has_its_pinned_status" in defined_functions("tests/test_release_checklist.py")
