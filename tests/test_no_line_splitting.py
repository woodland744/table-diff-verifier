"""No code under src/ splits or reads untrusted text by lines (workspace CLAUDE.md: line splitting).

str.splitlines() and readlines() split on CR, U+0085, U+2028 and U+2029 as well as LF, and text-mode
open() translates newlines; tools disagree on these characters. The package reads bytes and splits
on "\\n" only. This test walks the AST of every module for these calls, and for every way of opening a
file in text mode (open, io.open, codecs.open, Path.open, os.fdopen, io.TextIOWrapper).
"""

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SOURCES = sorted((REPO / "src").rglob("*.py"))
FORBIDDEN_METHODS = {"splitlines", "readlines", "read_text", "write_text"}


# Calls that open a file in a mode: open(file, mode), io.open, codecs.open, Path.open(mode) (the mode is
# its first argument), os.fdopen(fd, mode). os.open returns a descriptor, never text, so it is allowed.
MODE_ARGUMENT = {"open": 1, "fdopen": 1}
TEXT_WRAPPERS = {"TextIOWrapper"}


def call_name(func):
    if isinstance(func, ast.Name):
        return func.id, None
    if isinstance(func, ast.Attribute):
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        return func.attr, owner
    return None, None


def violations(tree):
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name, owner = call_name(node.func)
        if name in FORBIDDEN_METHODS or name in TEXT_WRAPPERS:
            found.append((node.lineno, name))
            continue
        if name not in MODE_ARGUMENT or (owner == "os" and name == "open"):
            continue
        # a bare open() or io/codecs.open() takes (file, mode); any other x.open() is Path.open(mode)
        position = MODE_ARGUMENT[name] if owner in (None, "io", "codecs", "os") else 0
        mode = node.args[position] if len(node.args) > position else next(
            (k.value for k in node.keywords if k.arg == "mode"), None)
        if not (isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" in mode.value):
            found.append((node.lineno, f"{name} in text mode"))
    return found


@pytest.mark.parametrize("path", SOURCES, ids=[str(p.relative_to(REPO)) for p in SOURCES])
def test_no_line_splitting_or_text_mode_reads(path):
    assert violations(ast.parse(path.read_bytes(), str(path))) == []


@pytest.mark.parametrize(("source", "expected"), [
    ("text.splitlines()", [(1, "splitlines")]),
    ("f.readlines()", [(1, "readlines")]),
    ("p.read_text('utf-8')", [(1, "read_text")]),
    ("open(p)", [(1, "open in text mode")]),
    ("open(p, 'r')", [(1, "open in text mode")]),
    ("open(p, mode=m)", [(1, "open in text mode")]),
    ("open(p, 'rb')", []),
    ("io.open(p, 'r')", [(1, "open in text mode")]),
    ("codecs.open(p, 'r', 'utf-8')", [(1, "open in text mode")]),
    ("path.open()", [(1, "open in text mode")]),
    ("path.open('r')", [(1, "open in text mode")]),
    ("path.open('rb')", []),
    ("os.fdopen(fd, 'r')", [(1, "fdopen in text mode")]),
    ("os.fdopen(fd, 'rb')", []),
    ("io.TextIOWrapper(raw)", [(1, "TextIOWrapper")]),
    ("os.open(p, os.O_RDONLY)", []),
    ("data.split(b'\\n')", []),
])
def test_the_guard_finds_each_form(source, expected):
    assert violations(ast.parse(source)) == expected


def test_the_guard_covers_the_package():
    assert "__init__.py" in {p.name for p in SOURCES}
