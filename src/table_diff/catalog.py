"""Relations and their columns, read from pg_catalog (U6, R2, R6; KTD4). Every lookup binds its parameters; no name is ever
spliced into SQL here."""

from dataclasses import dataclass, field

from table_diff.errors import EngineError

RELATION_KINDS = ("r", "v", "m", "p")        # tables, views, materialized views, partitioned tables

RELATION = """SELECT c.oid, c.relkind FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
              WHERE n.nspname = %s AND c.relname = %s AND c.relkind = ANY(%s)"""
COLUMNS = """SELECT a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod), t.typname, tn.nspname, t.typtype
             FROM pg_catalog.pg_attribute a
             JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
             JOIN pg_catalog.pg_namespace tn ON tn.oid = t.typnamespace
             WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum"""


@dataclass(frozen=True)
class Column:
    name: str
    formatted: str           # how format_type prints the type, modifier included: a difference of it is a retype
    type_name: str           # pg_type.typname
    type_schema: str         # the schema of the type: only pg_catalog's own types are the built-ins
    type_kind: str           # pg_type.typtype: b base, e enum, d domain, c composite, r range, ...


# The read closure (decision 0007): the relation, the relations a view reads (through its rewrite rule, recursively), and the
# children of every table in the set (partitions and inheritance, recursively). A materialized view is a leaf: its stored rows
# are what is read. `LOCK` reaches views and children; it does not reach a materialized view.
CLOSURE_MEMBERS = """WITH RECURSIVE edges(parent, child) AS (
    SELECT r.ev_class, d.refobjid FROM pg_catalog.pg_rewrite r
      JOIN pg_catalog.pg_class v ON v.oid = r.ev_class AND v.relkind = 'v'
      JOIN pg_catalog.pg_depend d ON d.classid = 'pg_catalog.pg_rewrite'::pg_catalog.regclass AND d.objid = r.oid
       AND d.refclassid = 'pg_catalog.pg_class'::pg_catalog.regclass
     WHERE d.refobjid <> r.ev_class
    UNION
    SELECT i.inhparent, i.inhrelid FROM pg_catalog.pg_inherits i
  ), members(oid) AS (
    SELECT (%s::pg_catalog.int8)::pg_catalog.oid
    UNION
    SELECT e.child FROM members m JOIN edges e ON e.parent = m.oid
  )"""
CLOSURE = "".join((CLOSURE_MEMBERS, """
  SELECT c.oid::pg_catalog.int8, n.nspname, c.relname, c.relkind::pg_catalog.text, c.relfilenode::pg_catalog.int8,
         (SELECT pg_catalog.md5(pg_catalog.string_agg(r.oid::pg_catalog.text || ':' || r.ev_action::pg_catalog.text, ',' ORDER BY r.oid))
            FROM pg_catalog.pg_rewrite r WHERE r.ev_class = c.oid),
         (SELECT pg_catalog.array_agg(i.inhrelid::pg_catalog.int8 ORDER BY i.inhrelid) FROM pg_catalog.pg_inherits i WHERE i.inhparent = c.oid)
    FROM members m JOIN pg_catalog.pg_class c ON c.oid = m.oid JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
   ORDER BY c.oid"""))
# What a view calls is read from its stored rule (builtin functions have no pg_depend entry, but their oids are in the rule):
# a function outside pg_catalog, a volatile function, a function that reads other relations or files, an operator outside
# pg_catalog, and any member of a relation kind the tool does not read.
READERS = ("query_to_xml", "query_to_xml_and_xmlschema", "query_to_xmlschema", "table_to_xml", "table_to_xml_and_xmlschema",
           "table_to_xmlschema", "schema_to_xml", "schema_to_xml_and_xmlschema", "schema_to_xmlschema", "database_to_xml",
           "database_to_xml_and_xmlschema", "database_to_xmlschema", "cursor_to_xml", "cursor_to_xmlschema", "ts_stat",
           "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file")
OPAQUE = "".join((CLOSURE_MEMBERS, """
  SELECT DISTINCT cls FROM (
    SELECT CASE WHEN p.pronamespace <> 'pg_catalog'::pg_catalog.regnamespace THEN 'function'
                WHEN p.provolatile = 'v' THEN 'volatile_function'
                WHEN p.proname = ANY(%s) THEN 'reading_function' END AS cls
      FROM members m JOIN pg_catalog.pg_class v ON v.oid = m.oid AND v.relkind = 'v'
      JOIN pg_catalog.pg_rewrite r ON r.ev_class = m.oid
      CROSS JOIN LATERAL pg_catalog.regexp_matches(r.ev_action::pg_catalog.text, ':(?:funcid|aggfnoid|opfuncid|winfnoid) ([0-9]+)', 'g') AS f(x)
      JOIN pg_catalog.pg_proc p ON p.oid = (f.x)[1]::pg_catalog.oid
    UNION ALL
    SELECT CASE WHEN o.oprnamespace <> 'pg_catalog'::pg_catalog.regnamespace THEN 'operator' END
      FROM members m JOIN pg_catalog.pg_class v ON v.oid = m.oid AND v.relkind = 'v'
      JOIN pg_catalog.pg_rewrite r ON r.ev_class = m.oid
      CROSS JOIN LATERAL pg_catalog.regexp_matches(r.ev_action::pg_catalog.text, ':opno ([0-9]+)', 'g') AS f(x)
      JOIN pg_catalog.pg_operator o ON o.oid = (f.x)[1]::pg_catalog.oid
    UNION ALL
    SELECT 'relkind_' || c.relkind::pg_catalog.text FROM members m JOIN pg_catalog.pg_class c ON c.oid = m.oid
     WHERE c.relkind NOT IN ('r', 'p', 'v', 'm')
  ) q WHERE cls IS NOT NULL ORDER BY 1"""))
ROW_SECURITY = "SELECT pg_catalog.bool_or(relrowsecurity OR relforcerowsecurity) FROM pg_catalog.pg_class WHERE oid::pg_catalog.int8 = ANY(%s::pg_catalog.int8[])"
HELD_LOCKS = """SELECT relation::pg_catalog.int8 FROM pg_catalog.pg_locks WHERE locktype = 'relation' AND pid = pg_catalog.pg_backend_pid()
                AND mode = 'AccessShareLock' AND database = (SELECT oid FROM pg_catalog.pg_database WHERE datname = pg_catalog.current_database())"""


@dataclass(frozen=True)
class Member:
    """One relation of a closure, with what a change to it would alter: its file, its definition, its children."""
    oid: int
    schema: str
    name: str
    kind: str
    filenode: int
    definition: str | None
    children: tuple


@dataclass(frozen=True)
class Closure:
    members: tuple          # Member, ordered by oid
    opaque: tuple           # classes of what the engine cannot see through: 'function', 'volatile_function', 'relkind_f', ...


def read_closure(connection, oid):
    """The read closure of a relation as the statement's snapshot sees it."""
    members = tuple(Member(row[0], row[1], row[2], row[3], row[4], row[5], tuple(row[6] or ())) for row in
                    connection.execute(CLOSURE, [oid]).fetchall())
    opaque = tuple(row[0] for row in connection.execute(OPAQUE, [oid, list(READERS)]).fetchall())
    return Closure(members, opaque)


def has_row_security(connection, oids):
    """True when any of these relations has row-level security enabled or forced (read from the catalog, so it does not depend
    on the language of an error message)."""
    if not oids:
        return False
    return bool(connection.execute(ROW_SECURITY, [list(oids)]).fetchone()[0])


def held_locks(connection):
    """The oids of the relations this backend holds an ACCESS SHARE lock on."""
    return {row[0] for row in connection.execute(HELD_LOCKS).fetchall()}


def unchanged(connection, relations):
    """After the run, from the committed catalog (a statement of its own, outside any transaction): every relation still has
    the name, oid and kind that were read, and its closure, whole, is what was recorded."""
    for relation in relations:
        if probe(connection, relation.schema, relation.name) != (relation.oid, relation.kind):
            return False
        if read_closure(connection, relation.oid) != relation.closure:
            return False
    return True


@dataclass
class Relation:
    schema: str
    name: str
    kind: str
    columns: list = field(default_factory=list)
    oid: int = 0
    closure: Closure | None = None

    def column(self, name):
        return next((c for c in self.columns if c.name == name), None)


def probe(connection, schema, name):
    """(oid, relkind) of the relation, or None: read before the run's transaction, only to know whether it can be locked."""
    found = connection.execute(RELATION, [schema, name, list(RELATION_KINDS)]).fetchone()
    return None if found is None else (found[0], found[1])


def read_relation(connection, schema, name, role="relation"):
    """The Relation `schema.name`, or EngineError(role, "relation_not_found"); the error never names it."""
    found = connection.execute(RELATION, [schema, name, list(RELATION_KINDS)]).fetchone()
    if found is None:
        raise EngineError(role, "relation_not_found")
    oid, kind = found
    rows = connection.execute(COLUMNS, [oid]).fetchall()
    return Relation(schema, name, kind, [Column(*row) for row in rows], oid)
