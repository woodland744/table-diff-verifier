"""Round 6 (decision 0009): the stored rule of a view is read through a list of what is known, and everything else is refused.
Five rounds enumerated what is dangerous and the reviewer found one more each time; this one enumerates what is known to be
safe. A rule is transparent only if every node tag in it is on `catalog.ALLOWED_TAGS` and every field name on
`catalog.ALLOWED_FIELDS` (the fields that carry an oid: a type, a function, an operator, a collation, a relation, among them),
plus the checks of rounds 4 and 5 on what those oids name. A new PostgreSQL node kind or field makes a view incomplete."""

import re
from pathlib import Path

import pytest

from conftest import connect
from table_diff import catalog, compare
from test_closure import ddl
from test_types import EXPECTED_AUDITED, refused

SCHEMA = "nodes"
REPO = Path(__file__).resolve().parents[1]
DECISION = REPO / "docs" / "decisions" / "0009-m2-fail-closed-rules.md"


@pytest.fixture
def loader():
    with connect("fixture_loader") as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        connection.execute(f"CREATE SCHEMA {SCHEMA}")
        yield connection
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def build(loader, *statements):
    for statement in statements:
        loader.execute(statement)


def run(before, after, hooks=None, **options):
    with connect("diff_reader") as reader:
        return compare.compare(reader, (SCHEMA, before), (SCHEMA, after), ["id"], _hooks=hooks, **options)


def final_state(sql):
    with connect("fixture_loader") as connection:
        return connection.execute(sql).fetchone()


# --- P1-1: a type the rule names in a field the scan did not know ---------------------------------------------------------------------

def test_json_value_returning_an_enum_is_refused_and_a_label_rename_in_the_window_cannot_give_identical(loader):
    build(loader, "CREATE TYPE nodes.e AS ENUM ('a', 'c')", "CREATE TABLE nodes.jb (id int, j jsonb)", "INSERT INTO nodes.jb VALUES (1, '{\"e\": \"a\"}')",
          "CREATE VIEW nodes.jv AS SELECT id, JSON_VALUE(j, '$.e' RETURNING nodes.e)::text AS v FROM nodes.jb",
          "CREATE TABLE nodes.jref (id int, v text)", "INSERT INTO nodes.jref VALUES (1, NULL)")
    assert run("jv", "jref")["outcome"] != "identical"           # the reviewer's control: without the race the two differ
    hook = lambda: ddl("UPDATE nodes.jb SET j = '{\"e\": \"c\"}' WHERE id = 1", "ALTER TYPE nodes.e RENAME VALUE 'a' TO 'b'")  # noqa: E731
    record = run("jv", "jref", {"after_catalog": hook})
    assert final_state("SELECT (SELECT v FROM nodes.jv WHERE id = 1), (SELECT v FROM nodes.jref WHERE id = 1)") == ("c", None)
    refused(record, "before", "unparsed_rule")


def test_json_value_returning_a_regclass_is_refused_and_renames_in_the_window_cannot_give_identical(loader):
    build(loader, "CREATE TABLE nodes.x1 (z int)", "CREATE TABLE nodes.x2 (z int)", "CREATE TABLE nodes.y (z int)",
          "CREATE TABLE nodes.jr (id int, j jsonb)", "INSERT INTO nodes.jr VALUES (1, '{\"t\": \"nodes.x2\"}')",
          "CREATE VIEW nodes.jrv AS SELECT id, JSON_VALUE(j, '$.t' RETURNING regclass)::oid::int8 AS v FROM nodes.jr",
          "CREATE TABLE nodes.jrref (id int, v int8)", "INSERT INTO nodes.jrref SELECT 1, 'nodes.x1'::regclass::oid::int8")
    hook = lambda: ddl("UPDATE nodes.jr SET j = '{\"t\": \"nodes.y\"}' WHERE id = 1", "ALTER TABLE nodes.x2 RENAME TO x9",  # noqa: E731
                       "ALTER TABLE nodes.x1 RENAME TO x2")
    record = run("jrv", "jrref", {"after_catalog": hook})
    assert final_state("SELECT (SELECT v FROM nodes.jrv WHERE id = 1) = (SELECT v FROM nodes.jrref WHERE id = 1)") == (False,)
    refused(record, "before", "unparsed_rule")


REFUSED = {   # constructs whose node kinds are not on the list: each is incomplete, class unparsed_rule (or a class that names the cause)
    "json_value": "SELECT id, JSON_VALUE(j, '$.a') AS v FROM nodes.jb",
    "json_query": "SELECT id, JSON_QUERY(j, '$.a')::text AS v FROM nodes.jb",
    "json_exists": "SELECT id, JSON_EXISTS(j, '$.a')::text AS v FROM nodes.jb",
    "json_table": "SELECT jt.id, jt.v FROM nodes.jb, JSON_TABLE(j, '$' COLUMNS (id int PATH '$.id', v text PATH '$.v')) jt",
    "json_object constructor": "SELECT id, JSON_OBJECT('a': id)::text AS v FROM nodes.jb",
    "is json predicate": "SELECT id, (j::text IS JSON)::text AS v FROM nodes.jb",
    "xmlelement": "SELECT id, XMLELEMENT(NAME a, id)::text AS v FROM nodes.jb",
    "tablesample": "SELECT id, j::text AS v FROM nodes.jb TABLESAMPLE SYSTEM (100)",
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_construct_whose_node_kind_is_not_on_the_list_is_refused(loader, name):
    build(loader, "CREATE TABLE nodes.jb (id int, j jsonb)", "INSERT INTO nodes.jb VALUES (1, '{}')", f"CREATE VIEW nodes.v AS {REFUSED[name]}",
          "CREATE TABLE nodes.ref (id int, v text)")
    record = run("v", "ref")
    assert (record["outcome"], record["complete"], record["rows"]) == ("incomplete", False, None), record["not_compared"]
    assert "unparsed_rule" in [item["class"] for item in record["not_compared"] if item["code"] == "opaque_dependency"], record["not_compared"]


# --- what worked before still works --------------------------------------------------------------------------------------------------

COMPLETE = {
    "cte": "WITH c AS (SELECT id, v FROM nodes.t) SELECT id, v FROM c",
    "recursive cte": "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 3) SELECT n AS id, 'x'::text AS v FROM r",
    "values": "SELECT column1 AS id, column2 AS v FROM (VALUES (1, 'a'), (2, 'b')) x",
    "union, intersect, except": "SELECT id, v FROM nodes.t UNION SELECT id, v FROM nodes.u INTERSECT SELECT id, v FROM nodes.u EXCEPT SELECT 9, 'z'",
    "union all": "SELECT id, v FROM nodes.t UNION ALL SELECT id, v FROM nodes.u",
    "distinct on": "SELECT DISTINCT ON (id) id, v FROM nodes.t ORDER BY id, v",
    "group by having": "SELECT id, max(v) AS v FROM nodes.t GROUP BY id HAVING count(*) > 0",
    "rollup": "SELECT id, max(v) AS v FROM nodes.t GROUP BY ROLLUP (id)",
    "order limit offset": "SELECT id, v FROM nodes.t ORDER BY id DESC LIMIT 2 OFFSET 0",
    "window rows frame": "SELECT id, v, sum(id) OVER (PARTITION BY v ORDER BY id ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS s FROM nodes.t",
    "case": "SELECT id, CASE WHEN id > 1 THEN 'a' ELSE v END AS v, CASE id WHEN 1 THEN 'x' ELSE 'y' END AS w FROM nodes.t",
    "coalesce, nullif, greatest": "SELECT id, coalesce(v, 'n') AS v, nullif(v, 'a') AS w, greatest(id, 2) AS g, least(id, 2) AS l FROM nodes.t",
    "is distinct from": "SELECT id, v FROM nodes.t WHERE v IS DISTINCT FROM 'a'",
    "between, in list, any": "SELECT id, v FROM nodes.t WHERE id BETWEEN 1 AND 3 AND id IN (1, 2, 3) AND id = ANY (ARRAY[1, 2])",
    "exists and in subquery": "SELECT id, v FROM nodes.t WHERE EXISTS (SELECT 1 FROM nodes.u WHERE u.id = t.id) AND id IN (SELECT id FROM nodes.u)",
    "scalar subquery": "SELECT id, (SELECT max(id) FROM nodes.u)::text AS v FROM nodes.t",
    "lateral": "SELECT t.id, s.v FROM nodes.t, LATERAL (SELECT v FROM nodes.u WHERE u.id = t.id) s",
    "left join using": "SELECT id, t.v FROM nodes.t LEFT JOIN nodes.u USING (id)",
    "boolean tests": "SELECT id, v FROM nodes.t WHERE (id > 1) IS NOT TRUE AND NOT (id < 0) OR false",
    "collate": "SELECT id, v COLLATE \"C\" AS v FROM nodes.t",
    "array subscript": "SELECT id, (ARRAY[v])[1] AS v FROM nodes.t",
    "row comparison": "SELECT id, v FROM nodes.t WHERE (id, v) < (9, 'z')",
    "row constructor shown as text": "SELECT id, ROW(id, v)::text AS v FROM nodes.t",
    "set returning function": "SELECT g AS id, 'x'::text AS v FROM generate_series(1, 3) g",
    "cast chain": "SELECT id, v::varchar(5)::text AS v, id::numeric(9, 2)::int AS n FROM nodes.t",
    "current_date and now": "SELECT id, v, current_date AS d, now() AS n FROM nodes.t",
}


@pytest.mark.parametrize("name", sorted(COMPLETE))
def test_ordinary_sql_still_reads_as_complete(loader, name):
    build(loader, "CREATE TABLE nodes.t (id int, v text)", "INSERT INTO nodes.t VALUES (1, 'a'), (2, 'b')",
          "CREATE TABLE nodes.u (id int, v text)", "INSERT INTO nodes.u VALUES (1, 'a')", f"CREATE VIEW nodes.v AS {COMPLETE[name]}",
          "CREATE TABLE nodes.ref (id int, v text)")
    record = run("v", "ref")
    assert [item for item in record["not_compared"] if item["code"] == "opaque_dependency"] == [], (name, record["not_compared"])


# --- the allowlists are pinned ------------------------------------------------------------------------------------------------------

def vocabulary(loader):
    """(tags, fields) of every stored rule in this database: the catalog's own views and everything the corpus built here."""
    tags, fields = catalog.rule_vocabulary(loader)
    return set(tags), set(fields)


def build_corpus(loader):
    build(loader, "CREATE TABLE nodes.t (id int, v text)", "CREATE TABLE nodes.u (id int, v text)", "CREATE TABLE nodes.jb (id int, j jsonb)")
    for index, body in enumerate(list(COMPLETE.values()) + list(REFUSED.values())):
        loader.execute(f"CREATE VIEW nodes.corpus{index} AS {body}")


def test_every_node_tag_and_field_the_server_emits_in_the_catalog_and_the_corpus_is_allowed_or_explicitly_refused(loader):
    build_corpus(loader)
    tags, fields = vocabulary(loader)
    assert catalog.ALLOWED_TAGS.isdisjoint(catalog.REFUSED_TAGS)
    assert sorted(tags - catalog.ALLOWED_TAGS - catalog.REFUSED_TAGS) == [], "a tag that is neither allowed nor explicitly refused"
    assert sorted(fields - catalog.ALLOWED_FIELDS - catalog.REFUSED_FIELDS) == [], "a field that is neither allowed nor explicitly refused"
    assert catalog.ALLOWED_FIELDS.isdisjoint(catalog.REFUSED_FIELDS)


def test_every_allowed_or_refused_tag_and_field_was_seen_in_the_catalog_or_the_corpus_so_the_lists_hold_no_unaudited_entry(loader):
    build_corpus(loader)
    tags, fields = vocabulary(loader)
    assert sorted(catalog.ALLOWED_TAGS - tags) == []
    assert sorted(catalog.ALLOWED_FIELDS - fields) == []
    assert sorted(catalog.REFUSED_TAGS - tags) == [] and sorted(catalog.REFUSED_FIELDS - fields) == []


def test_a_view_with_a_tag_or_a_field_that_is_not_listed_is_unparsed():
    """The query itself, against stored text: an unlisted tag and an unlisted field each make a rule unparsed, an escaped
    space in a name cannot make the scan see a field that is not there."""
    with connect("diff_reader") as reader:
        def unparsed(text):
            return reader.execute(catalog.UNKNOWN_NODES, [text, sorted(catalog.ALLOWED_TAGS), sorted(catalog.ALLOWED_FIELDS)]).fetchone()[0]
        assert unparsed("{QUERY :commandType 1 :rtable ({RANGETBLENTRY :relid 5 :inh true})}") is False
        assert unparsed("{QUERY :commandType 1 :rtable ({JSONEXPR :op 1})}") is True
        assert unparsed("{QUERY :commandType 1 :newfield 5}") is True
        assert unparsed("{QUERY :resname a\\ :newfield\\ 5 :commandType 1}") is False


def test_a_closure_read_with_a_narrower_list_of_tags_or_fields_is_unparsed_and_the_audited_lists_are_not(loader):
    """The scan itself, on a real rule: a tag or a field that is not on the list it is given makes the closure unparsed."""
    build(loader, "CREATE TABLE nodes.t (id int, v text)", "CREATE VIEW nodes.v AS SELECT id, lower(v) AS v FROM nodes.t WHERE id > 0")
    with connect("diff_reader") as reader:
        oid = reader.execute("SELECT 'nodes.v'::regclass::int8").fetchone()[0]
        assert catalog.read_closure(reader, oid).opaque == ()
        assert catalog.read_closure(reader, oid, tags=sorted(catalog.ALLOWED_TAGS - {"OPEXPR"})).opaque == ("unparsed_rule",)
        assert catalog.read_closure(reader, oid, fields=sorted(catalog.ALLOWED_FIELDS - {"varattno"})).opaque == ("unparsed_rule",)


# --- the table of reasons (decision 0009) is pinned ---------------------------------------------------------------------------------------

def table_keys(text, heading):
    section = text[text.index(heading):]
    section = section[:section.index("\n## ")] if "\n## " in section else section
    return [row.split("|")[1].strip().strip("`") for row in section.splitlines() if re.match(r"^\| `", row)]


def test_the_decision_names_a_reason_for_every_allowed_node_tag_audited_type_and_pinned_setting_and_no_other():
    text = DECISION.read_text("utf-8")
    assert sorted(table_keys(text, "## Node tags")) == sorted(catalog.ALLOWED_TAGS)
    assert sorted(table_keys(text, "## Types")) == sorted(["immutable builtin types", "domain", "array", "composite"] + EXPECTED_AUDITED)
    assert sorted(table_keys(text, "## Settings")) == sorted(compare.SETTINGS)
