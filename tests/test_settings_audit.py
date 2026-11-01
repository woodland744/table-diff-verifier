"""Round 7 (decision 0009, "Session settings audit"): every setting a role, a database or a connection request can set is either
pinned by the engine or named in the audit table of the decision with the reason it cannot change a compared value. A server that
has a setting the audit does not name fails this test, so a new PostgreSQL release is audited before it is trusted."""

import re
from pathlib import Path

from conftest import connect
from table_diff import compare

DECISION = Path(__file__).resolve().parents[1] / "docs" / "decisions" / "0009-m2-fail-closed-rules.md"
CONTEXTS = ("user", "superuser", "backend", "superuser-backend")      # the contexts that ALTER ROLE/DATABASE SET or the connection can set


def audit_rows(text):
    section = text.split("## Session settings audit", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        if re.match(r"^\| (?!Category|---)", line):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            assert len(cells) == 3 and cells[2], line
            rows.append((cells[0], re.findall(r"`([^`]+)`", cells[1]), cells[2]))
    return rows


def test_every_setting_a_role_can_change_is_pinned_or_audited_in_the_decision_and_no_other():
    with connect("diff_reader") as connection:
        actual = {name.lower() for (name,) in connection.execute("SELECT name FROM pg_settings WHERE context = ANY(%s)", [list(CONTEXTS)])}
    pinned = {name.lower() for name in compare.SETTINGS}
    listed = [name.lower() for _, names, _ in audit_rows(DECISION.read_text("utf-8")) for name in names]
    assert len(listed) == len(set(listed)), sorted(name for name in set(listed) if listed.count(name) > 1)
    assert pinned <= actual, sorted(pinned - actual)
    assert not pinned & set(listed), sorted(pinned & set(listed))
    assert actual - pinned - set(listed) == set(), ("not audited", sorted(actual - pinned - set(listed)))
    assert set(listed) - actual == set(), ("not a setting of this server", sorted(set(listed) - actual))
