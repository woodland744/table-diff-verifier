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


@dataclass
class Relation:
    schema: str
    name: str
    kind: str
    columns: list = field(default_factory=list)

    def column(self, name):
        return next((c for c in self.columns if c.name == name), None)


def read_relation(connection, schema, name, role="relation"):
    """The Relation `schema.name`, or EngineError(role, "relation_not_found"); the error never names it."""
    found = connection.execute(RELATION, [schema, name, list(RELATION_KINDS)]).fetchone()
    if found is None:
        raise EngineError(role, "relation_not_found")
    oid, kind = found
    rows = connection.execute(COLUMNS, [oid]).fetchall()
    return Relation(schema, name, kind, [Column(*row) for row in rows])
