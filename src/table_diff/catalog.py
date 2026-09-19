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


MATVIEWS_UNDER = """WITH RECURSIVE deps(oid) AS (
    SELECT %s::pg_catalog.oid
    UNION
    SELECT d.refobjid FROM deps
      JOIN pg_catalog.pg_rewrite r ON r.ev_class = deps.oid
      JOIN pg_catalog.pg_depend d ON d.classid = 'pg_catalog.pg_rewrite'::pg_catalog.regclass AND d.objid = r.oid
       AND d.refclassid = 'pg_catalog.pg_class'::pg_catalog.regclass AND d.refobjid <> deps.oid)
  SELECT c.oid, c.relfilenode FROM pg_catalog.pg_class c JOIN deps ON deps.oid = c.oid WHERE c.relkind = 'm' ORDER BY c.oid"""
FILENODES_NOW = "SELECT oid, relfilenode FROM pg_catalog.pg_class WHERE oid = ANY(%s)"


@dataclass
class Relation:
    schema: str
    name: str
    kind: str
    columns: list = field(default_factory=list)
    oid: int = 0

    def column(self, name):
        return next((c for c in self.columns if c.name == name), None)


def probe(connection, schema, name):
    """(oid, relkind) of the relation, or None: read before the run's transaction, only to know whether it can be locked."""
    found = connection.execute(RELATION, [schema, name, list(RELATION_KINDS)]).fetchone()
    return None if found is None else (found[0], found[1])


def matviews_under(connection, oid):
    """[(oid, relfilenode)] of the materialized views the relation is or reads through views, as the transaction sees them.
    `LOCK` refuses a materialized view and does not reach one through a view, so these are watched instead (decision 0006)."""
    return [(row[0], row[1]) for row in connection.execute(MATVIEWS_UNDER, [oid]).fetchall()]


def matviews_changed(connection, watched):
    """True when any watched materialized view has another file now, or is gone: read outside any transaction, so it is the
    committed state of this moment and not the run's snapshot."""
    if not watched:
        return False
    now = dict(connection.execute(FILENODES_NOW, [[oid for oid, _ in watched]]).fetchall())
    return any(now.get(oid) != filenode for oid, filenode in watched)


def read_relation(connection, schema, name, role="relation"):
    """The Relation `schema.name`, or EngineError(role, "relation_not_found"); the error never names it."""
    found = connection.execute(RELATION, [schema, name, list(RELATION_KINDS)]).fetchone()
    if found is None:
        raise EngineError(role, "relation_not_found")
    oid, kind = found
    rows = connection.execute(COLUMNS, [oid]).fetchall()
    return Relation(schema, name, kind, [Column(*row) for row in rows], oid)
