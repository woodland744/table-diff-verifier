"""The comparison engine (U7, R3, R4, R7, R9, R12, R13; KTD5, KTD6): exact counts and capped examples, from one snapshot,
computed by PostgreSQL.

One REPEATABLE READ, READ ONLY transaction, under settings this module sets itself (never the role's defaults), reads the
catalog and then both relations. Rows with a duplicate or NULL key are counted and withheld from pairing on both sides; the
rest is paired by a full outer join on the key, and one aggregate per kind counts what differs. Text keys and values are
compared under the "C" collation, integer and numeric columns of different types through numeric. Nothing is copied into this
process but counts and capped examples. Every statement is composed with psycopg's sql.Identifier and sql.Literal only.

The result is the diff record of docs/comparison-rules.md. Every error is an EngineError that names a role and a code and
never a value; a run that ends at its deadline reports `timed_out` and no counts."""

import time

import psycopg
from psycopg import sql

from table_diff import catalog, rules
from table_diff.errors import EngineError

DEFAULT_TIMEOUT = 300.0
DEFAULT_EXAMPLES = 20
SETTINGS = {"TimeZone": "UTC", "DateStyle": "ISO, MDY", "extra_float_digits": "1", "bytea_output": "hex", "IntervalStyle": "postgres"}
BEGIN = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"


class Timeout(Exception):
    """The run's deadline passed or a statement was cancelled by it."""


def alias(prefix, index):
    return "".join((prefix, str(index)))


def ident(prefix, index):
    return sql.Identifier(alias(prefix, index))


def join(parts, separator=", "):
    return sql.SQL(separator).join(parts)


class Session:
    """The one transaction of a run, with its deadline."""

    def __init__(self, connection, timeout):
        self.connection = connection
        self.deadline = time.monotonic() + timeout
        self.timeout = timeout

    def remaining_ms(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Timeout()
        return max(1, int(left * 1000))

    def start(self):
        self.connection.execute(BEGIN)
        settings = [sql.SQL("set_config({}, {}, true)").format(sql.Literal(name), sql.Literal(value)) for name, value in SETTINGS.items()]
        extra = [sql.SQL("set_config({}, {}, true)").format(sql.Literal("lock_timeout"), sql.Literal("".join((str(min(int(self.timeout) + 1, 10)), "s")))),
                 sql.SQL("set_config({}, {}, true)").format(sql.Literal("idle_in_transaction_session_timeout"),
                                                            sql.Literal("".join((str(int(self.timeout) + 60), "s"))))]
        self.connection.execute(sql.SQL("SELECT {}").format(join(settings + extra)))

    def run(self, statement, params=None):
        """Execute with the time that remains as this statement's limit; a cancellation is the deadline."""
        milliseconds = self.remaining_ms()
        try:
            self.connection.execute("SELECT set_config('statement_timeout', %s, true)", [str(milliseconds)])
            return self.connection.execute(statement, params).fetchall()
        except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
            raise Timeout() from None

    def finish(self):
        try:
            self.connection.execute("ROLLBACK")
        except psycopg.Error:
            pass


class Plan:
    """The SQL of one comparison: key expressions, compared columns and the shared WITH clause."""

    def __init__(self, before, after, classes):
        self.before = sql.Identifier(before[0], before[1])
        self.after = sql.Identifier(after[0], after[1])
        self.key = classes.key
        self.key_modes = [classes.key_modes[n] for n in classes.key]
        self.compared = classes.compared

    def key_expr(self, index):
        column = sql.Identifier(self.key[index])
        mode = self.key_modes[index]
        if mode == "text":
            return sql.SQL('{} COLLATE "C"').format(column)
        if mode == "numeric":
            return sql.SQL("{}::numeric").format(column)
        return column

    def key_exprs(self):
        return [self.key_expr(i) for i in range(len(self.key))]

    def not_null(self):
        return join([sql.SQL("{} IS NOT NULL").format(sql.Identifier(n)) for n in self.key], " AND ")

    def any_null(self):
        return join([sql.SQL("{} IS NULL").format(sql.Identifier(n)) for n in self.key], " OR ")

    def side(self, relation):
        keys = [sql.SQL("{} AS {}").format(self.key_expr(i), ident("k", i)) for i in range(len(self.key))]
        values = [sql.SQL("{} AS {}").format(sql.Identifier(name), ident("c", i)) for i, (name, _) in enumerate(self.compared)]
        partition = join(self.key_exprs())
        return sql.SQL("SELECT {cols}, count(*) OVER (PARTITION BY {partition}) AS n FROM {relation} WHERE {not_null}").format(
            cols=join(keys + values), partition=partition, relation=relation, not_null=self.not_null())

    def key_match(self, left, right):
        return join([sql.SQL("{l}.{k} = {r}.{k}").format(l=sql.Identifier(left), r=sql.Identifier(right), k=ident("k", i))
                     for i in range(len(self.key))], " AND ")

    def clean(self, side, other_dup):
        return sql.SQL("SELECT * FROM {side} s WHERE n = 1 AND NOT EXISTS (SELECT 1 FROM {dup} d WHERE {match})").format(
            side=sql.Identifier(side), dup=sql.Identifier(other_dup), match=self.key_match("d", "s"))

    def with_clause(self):
        keys = join([ident("k", i) for i in range(len(self.key))])
        joined_cols = [sql.SQL("b.{k} AS {a}").format(k=ident("k", i), a=ident("bk", i)) for i in range(len(self.key))]
        joined_cols += [sql.SQL("a.{k} AS {a}").format(k=ident("k", i), a=ident("ak", i)) for i in range(len(self.key))]
        joined_cols += [sql.SQL("b.{c} AS {a}").format(c=ident("c", i), a=ident("bc", i)) for i in range(len(self.compared))]
        joined_cols += [sql.SQL("a.{c} AS {a}").format(c=ident("c", i), a=ident("ac", i)) for i in range(len(self.compared))]
        return sql.SQL(
            "WITH side_b AS ({sb}), side_a AS ({sa}), "
            "dup_b AS (SELECT DISTINCT {keys} FROM side_b WHERE n > 1), dup_a AS (SELECT DISTINCT {keys} FROM side_a WHERE n > 1), "
            "clean_b AS ({cb}), clean_a AS ({ca}), "
            "joined AS (SELECT {cols} FROM clean_b b FULL OUTER JOIN clean_a a ON {on}) ").format(
            sb=self.side(self.before), sa=self.side(self.after), keys=keys, cb=self.clean("side_b", "dup_a"), ca=self.clean("side_a", "dup_b"),
            cols=join(joined_cols), on=self.key_match("b", "a"))

    def differs(self, index):
        name, mode = self.compared[index]
        left, right = ident("bc", index), ident("ac", index)
        if mode == "numeric":
            return sql.SQL("({l}::numeric IS DISTINCT FROM {r}::numeric)").format(l=left, r=right)
        if mode == "text":
            return sql.SQL('({l} COLLATE "C" IS DISTINCT FROM {r} COLLATE "C")').format(l=left, r=right)
        return sql.SQL("({l} IS DISTINCT FROM {r})").format(l=left, r=right)

    def both(self):
        return sql.SQL("{b} IS NOT NULL AND {a} IS NOT NULL").format(b=ident("bk", 0), a=ident("ak", 0))

    def totals(self, relation):
        return sql.SQL("SELECT count(*), count(*) FILTER (WHERE {nulls}) FROM {relation}").format(nulls=self.any_null(), relation=relation)

    def counts(self):
        any_change = join([self.differs(i) for i in range(len(self.compared))], " OR ") if self.compared else sql.SQL("false")
        per_column = [sql.SQL("count(*) FILTER (WHERE {both} AND {d})").format(both=self.both(), d=self.differs(i)) for i in range(len(self.compared))]
        withheld = "(SELECT count(*) FROM {side} s WHERE n = 1 AND EXISTS (SELECT 1 FROM {dup} d WHERE {match}))"
        fixed = [
            sql.SQL("(SELECT count(*) FROM dup_b)"), sql.SQL("(SELECT count(*) FROM dup_a)"),
            sql.SQL("(SELECT count(*) FROM side_b WHERE n > 1)"), sql.SQL("(SELECT count(*) FROM side_a WHERE n > 1)"),
            sql.SQL(withheld).format(side=sql.Identifier("side_b"), dup=sql.Identifier("dup_a"), match=self.key_match("d", "s")),
            sql.SQL(withheld).format(side=sql.Identifier("side_a"), dup=sql.Identifier("dup_b"), match=self.key_match("d", "s")),
            sql.SQL("count(*) FILTER (WHERE {both})").format(both=self.both()),
            sql.SQL("count(*) FILTER (WHERE {a} IS NULL)").format(a=ident("ak", 0)),
            sql.SQL("count(*) FILTER (WHERE {b} IS NULL)").format(b=ident("bk", 0)),
            sql.SQL("count(*) FILTER (WHERE {both} AND ({any}))").format(both=self.both(), any=any_change),
        ]
        return sql.SQL("{with_clause} SELECT {cols} FROM joined").format(with_clause=self.with_clause(), cols=join(fixed + per_column))

    def texts(self, prefix, count):
        # aliased: a select-list name would otherwise shadow the column of the same name in ORDER BY
        return join([sql.SQL("{}::text AS {}").format(ident(prefix, i), ident("t", i)) for i in range(count)])

    def order(self, prefix, count):
        return join([ident(prefix, i) for i in range(count)])

    def example_query(self, where, prefix, extra=sql.SQL("")):
        n = len(self.key)
        return sql.SQL("{with_clause} SELECT {texts}{extra} FROM joined WHERE {where} ORDER BY {order} LIMIT %s").format(
            with_clause=self.with_clause(), texts=self.texts(prefix, n), extra=extra, where=where, order=self.order(prefix, n))

    def duplicate_query(self, side):
        n = len(self.key)
        return sql.SQL("{with_clause} SELECT {texts} FROM {side} ORDER BY {order} LIMIT %s").format(
            with_clause=self.with_clause(), texts=self.texts("k", n), side=sql.Identifier(side), order=self.order("k", n))

    def null_query(self, relation):
        n = len(self.key)
        selects = join([sql.SQL("{} AS {}").format(self.key_expr(i), ident("s", i)) for i in range(n)])
        order = join([sql.SQL("{} NULLS LAST").format(ident("s", i)) for i in range(n)])
        return sql.SQL("SELECT {texts} FROM (SELECT DISTINCT {selects} FROM {relation} WHERE {nulls}) d ORDER BY {order} LIMIT %s").format(
            texts=self.texts("s", n), selects=selects, relation=relation, nulls=self.any_null(), order=order)


def not_compared_items(classes, counts):
    items = [{"code": code, "column": name} for name, code in classes.not_compared]
    for side in ("before", "after"):
        if counts["null_key_rows"][side]:
            items.append({"code": "null_key", "side": side})
        if counts["duplicate_keys"][side]:
            items.append({"code": "duplicate_key", "side": side})
    return sorted(items, key=lambda item: (item["code"], item.get("column") or item["side"]))


def outcome_of(different, items):
    return ("different", 1) if different else (("incomplete", 2) if items else ("identical", 0))


def record_shell(classes, items, timed_out):
    return {"timed_out": timed_out, "key": classes.key, "excluded": classes.excluded,
            "schema": {"added": classes.added, "removed": classes.removed, "retyped": classes.retyped, "order_changed": classes.order_changed},
            "columns": {"key": classes.key, "compared": [n for n, _ in classes.compared], "excluded": classes.excluded,
                        "one_side": classes.one_side, "not_compared": [n for n, _ in classes.not_compared]}}


def timed_out_record(classes):
    items = [{"code": "timed_out"}] + [{"code": code, "column": name} for name, code in classes.not_compared]
    items.sort(key=lambda item: (item["code"], item.get("column") or ""))
    different = bool(classes.added or classes.removed or classes.retyped)
    outcome, code = outcome_of(different, items)
    return {"outcome": outcome, "exit": code, "complete": False, **record_shell(classes, items, True), "rows": None, "changed": None,
            "not_compared": items, "examples": None}


def read_counts(session, plan, totals_before, totals_after, cap, show_values):
    key_count = len(plan.key)
    row = session.run(plan.counts())[0]
    dup_keys_b, dup_keys_a, dup_rows_b, dup_rows_a, held_b, held_a, paired, only_b, only_a, changed_rows, *per_column = row
    counts = {
        "before": totals_before[0], "after": totals_after[0], "paired": paired, "only_before": only_b, "only_after": only_a,
        "unchanged": paired - changed_rows, "changed": changed_rows,
        "duplicate_keys": {"before": dup_keys_b, "after": dup_keys_a}, "duplicate_rows": {"before": dup_rows_b, "after": dup_rows_a},
        "withheld_by_other_side": {"before": held_b, "after": held_a}, "null_key_rows": {"before": totals_before[1], "after": totals_after[1]},
    }
    for side, only in (("before", "only_before"), ("after", "only_after")):
        classes = (counts["paired"] + counts[only] + counts["duplicate_rows"][side] + counts["withheld_by_other_side"][side]
                   + counts["null_key_rows"][side])
        if classes != counts[side]:
            raise EngineError("engine", "partition_mismatch")
    changed = {name: per_column[i] for i, (name, _) in enumerate(plan.compared)}
    examples = {"only_before": [], "only_after": [], "duplicate_before": [], "duplicate_after": [], "null_key_before": [],
                "null_key_after": [], "changed": {name: [] for name in changed}}
    values = {}
    if cap > 0:
        listing = lambda query: [list(r) for r in session.run(query, [cap])]  # noqa: E731
        examples["only_before"] = listing(plan.example_query(sql.SQL("{} IS NULL").format(ident("ak", 0)), "bk"))
        examples["only_after"] = listing(plan.example_query(sql.SQL("{} IS NULL").format(ident("bk", 0)), "ak"))
        examples["duplicate_before"] = listing(plan.duplicate_query("dup_b"))
        examples["duplicate_after"] = listing(plan.duplicate_query("dup_a"))
        examples["null_key_before"] = listing(plan.null_query(plan.before)) if totals_before[1] else []
        examples["null_key_after"] = listing(plan.null_query(plan.after)) if totals_after[1] else []
        for i, (name, _) in enumerate(plan.compared):
            if not changed[name]:
                continue
            where = sql.SQL("{both} AND {d}").format(both=plan.both(), d=plan.differs(i))
            extra = sql.SQL(", {}::text, {}::text").format(ident("bc", i), ident("ac", i)) if show_values else sql.SQL("")
            rows = session.run(plan.example_query(where, "bk", extra), [cap])
            examples["changed"][name] = [list(r[:key_count]) for r in rows]
            if show_values:
                values[name] = [{"key": list(r[:key_count]), "before": r[key_count], "after": r[key_count + 1]} for r in rows]
    if show_values:
        examples["changed_values"] = values
    return counts, changed, examples


def compare(connection, before, after, key, exclude=(), max_examples=DEFAULT_EXAMPLES, timeout=DEFAULT_TIMEOUT, show_values=False,
            _hooks=None):
    """The diff record of two relations ((schema, name) each) on `key`, read in one snapshot as the connection's role.

    The connection must be in autocommit mode: the engine begins and ends its own transaction. `exclude` names columns left out
    of the value comparison, `max_examples` caps each kind of example (0 gives counts only), `timeout` is a deadline in seconds
    for the whole run, and `show_values` adds the before and after values of changed examples."""
    if not connection.autocommit:
        raise EngineError("connection", "autocommit_required")
    hooks = _hooks or {}
    session = Session(connection, timeout)
    classes = None
    try:
        session.start()
        relation_before = catalog.read_relation(connection, before[0], before[1], role="before")
        relation_after = catalog.read_relation(connection, after[0], after[1], role="after")
        classes = rules.classify(relation_before, relation_after, list(key), list(exclude))
        if hooks.get("after_catalog"):
            hooks["after_catalog"]()
        plan = Plan(before, after, classes)
        totals_before = session.run(plan.totals(plan.before))[0]
        totals_after = session.run(plan.totals(plan.after))[0]
        counts, changed, examples = read_counts(session, plan, totals_before, totals_after, max_examples, show_values)
        items = not_compared_items(classes, counts)
        different = bool(classes.added or classes.removed or classes.retyped or counts["only_before"] or counts["only_after"]
                         or any(changed.values()))
        outcome, code = outcome_of(different, items)
        return {"outcome": outcome, "exit": code, "complete": not items, **record_shell(classes, items, False), "rows": counts,
                "changed": changed, "not_compared": items, "examples": examples}
    except Timeout:
        if classes is None:
            raise EngineError("engine", "timed_out_before_the_schema_was_read") from None
        session.finish()
        return timed_out_record(classes)
    except EngineError:
        raise
    except psycopg.errors.InsufficientPrivilege:
        raise EngineError("database", "permission_denied") from None
    except psycopg.Error:
        raise EngineError("database", "database_error") from None
    finally:
        session.finish()
