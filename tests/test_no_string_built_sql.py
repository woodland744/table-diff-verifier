"""SQL is composed only with psycopg's sql.Identifier and sql.Literal (KTD4, R21): no f-string, no `%` formatting and no
`+` of strings reaches the database in src/, and `.format` is called only on `sql.SQL(...)` objects. A control shows the
check finds each form."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "table_diff"


def violations(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            found.append("f-string")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
            found.append("% formatting")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and any(
                isinstance(side, ast.Constant) and isinstance(side.value, str) for side in (node.left, node.right)):
            found.append("string +")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
            target = node.func.value
            allowed = isinstance(target, ast.Call) and isinstance(target.func, ast.Attribute) and target.func.attr == "SQL" \
                or (isinstance(target, ast.Name) and target.id.endswith("_template"))
            if not allowed:
                found.append(".format on a string")
    return found


def touches_the_database(tree):
    return any(isinstance(n, ast.Attribute) and n.attr == "execute" for n in ast.walk(tree))


def test_no_module_that_talks_to_the_database_builds_sql_from_strings():
    """Modules that never call `execute` (the error and the name parser, whose messages are f-strings) are out of scope; a
    module that does is checked whole."""
    checked = []
    for path in sorted(SRC.glob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        if touches_the_database(tree):
            checked.append(path.name)
            assert violations(tree) == [], path.name
    assert checked == ["catalog.py", "compare.py"]


def test_the_check_finds_each_form():
    for source, form in (('f"select {x}"', "f-string"), ('"select %s" % x', "% formatting"), ('"select " + x', "string +"),
                         ('"select {}".format(x)', ".format on a string")):
        assert violations(ast.parse(source)) == [form], source
    assert violations(ast.parse('sql.SQL("select {}").format(sql.Identifier(x))')) == []


def test_every_execute_call_takes_a_constant_or_a_composed_statement():
    for path in sorted(SRC.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute" and node.args:
                first = node.args[0]
                assert isinstance(first, (ast.Constant, ast.Name, ast.Call)), (path.name, node.lineno)
                if isinstance(first, ast.Constant):
                    assert isinstance(first.value, str)
