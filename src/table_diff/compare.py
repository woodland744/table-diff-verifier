"""The comparison engine (U7, R3, R4, R7, R9, R12, R13; KTD5, KTD6): exact counts and capped examples, from one snapshot,
computed by PostgreSQL.

One REPEATABLE READ, READ ONLY transaction, under settings this module sets itself (never the role's defaults), reads the
catalog and then both relations. Rows with a duplicate or NULL key are counted and withheld from pairing on both sides; the
rest is paired by a full outer join on the key, and one aggregate per kind counts what differs. Text keys and values are
compared under the "C" collation, integer and numeric columns of different types through numeric. Nothing is copied into this
process but counts and capped examples. Every statement is composed with psycopg's sql.Identifier and sql.Literal only.

The result is the diff record of docs/comparison-rules.md. Every error is an EngineError that names a role and a code and
never a value; a run that ends at its deadline reports `timed_out`, with the counts only when their statement had finished.

Order matters (docs/comparison-rules.md section 7, decision 0006): the relations are locked in ACCESS SHARE mode before the
statement that takes the snapshot, because TRUNCATE and rewriting ALTER TABLE are not MVCC-safe; row security is off, so a
policy raises an error instead of filtering rows."""

import time

import psycopg
from psycopg import sql

from table_diff import catalog, rules
from table_diff.errors import EngineError

DEFAULT_TIMEOUT = 300.0
DEFAULT_EXAMPLES = 20
SETTINGS = {"TimeZone": "UTC", "DateStyle": "ISO, MDY", "extra_float_digits": "1", "bytea_output": "hex", "IntervalStyle": "postgres",
            "row_security": "off", "search_path": "pg_catalog, pg_temp",
            "jit": "off",      # the closure query is large and its estimated cost would switch JIT on: 70 ms of compiling per read
            "timezone_abbreviations": "Default", "array_nulls": "on",    # both enter the input functions of the audited types (decision 0009)
            "quote_all_identifiers": "off",     # changes quote_ident, an immutable pg_catalog function (decision 0009, settings audit)
            "gin_fuzzy_search_limit": "0"}      # a nonzero limit makes a GIN index scan return a random subset
BEGIN = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"


class Timeout(Exception):
    """The run's deadline passed or a statement was cancelled by it."""


class Changed(Exception):
    """A relation was replaced under the run in a way the locks do not cover."""


class NotLockable(Exception):
    """A member of the closure that the role cannot lock: the engine cannot guarantee its state (`sides` say whose it is)."""

    def __init__(self, sides):
        super().__init__()
        self.sides = sides


def named(kind, side):
    return "_".join((kind, side))


def alias(prefix, index):
    return "".join((prefix, str(index)))


def ident(prefix, index):
    return sql.Identifier(alias(prefix, index))


def join(parts, separator=", "):
    return sql.SQL(separator).join(parts)


class Session:
    """The one transaction of a run, with its deadline."""

    def __init__(self, connection, timeout, hooks=None):
        self.connection = connection
        self.deadline = time.monotonic() + timeout
        self.timeout = timeout
        self.hooks = hooks or {}
        self.oids = []          # the closure's relations once known: what an error may be about
        self.pid = None

    def remaining_ms(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Timeout()
        return max(1, int(left * 1000))

    def lock(self, relations):
        """Begin, and take ACCESS SHARE on every relation before anything takes the snapshot: the first query of a REPEATABLE
        READ transaction does, and a TRUNCATE or table rewrite that commits after it would be read as an empty or new file.
        `SET LOCAL` and `LOCK` take no snapshot. The wait is bounded by what remains of the run's deadline."""
        self.connection.execute(BEGIN)
        if not relations:
            return
        try:
            self.connection.execute(sql.SQL("SET LOCAL lock_timeout = {}").format(sql.Literal("".join((str(self.remaining_ms()), "ms")))))
            self.connection.execute(sql.SQL("LOCK TABLE {} IN ACCESS SHARE MODE").format(join(relations)))
        except (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled, psycopg.errors.DeadlockDetected):
            raise Timeout() from None
        except (psycopg.errors.UndefinedTable, psycopg.errors.WrongObjectType):
            raise Changed() from None

    def settings(self):
        """The engine's own settings; this is the first query, so it takes the snapshot, after the locks."""
        settings = [sql.SQL("set_config({}, {}, true)").format(sql.Literal(name), sql.Literal(value)) for name, value in SETTINGS.items()]
        extra = [sql.SQL("set_config({}, {}, true)").format(sql.Literal("lock_timeout"), sql.Literal("".join((str(min(int(self.timeout) + 1, 10)), "s")))),
                 sql.SQL("set_config({}, {}, true)").format(sql.Literal("idle_in_transaction_session_timeout"),
                                                            sql.Literal("".join((str(int(self.timeout) + 60), "s"))))]
        row = self.connection.execute(sql.SQL("SELECT {}, pg_backend_pid()").format(join(settings + extra))).fetchone()
        self.pid = row[-1]      # read here, in the statement that takes the snapshot: after a cancelled statement the transaction is aborted

    def hold(self, members_by_side, inputs=()):
        """Make sure this transaction holds ACCESS SHARE on every member of the closure that can be locked, and prove it from
        pg_locks. The first LOCK reached what it reaches (views, children); what it did not reach is locked by name now, and
        whether the lock landed on the relation that was fingerprinted is read back from pg_locks: a name that was renamed to
        another relation after the snapshot locks that other relation, which is not the one wanted. A materialized view cannot
        be locked by LOCK, so it is read with LIMIT 0, which takes the same lock. A member the role may not lock (it reads it
        only through a view) cannot be guaranteed: NotLockable, an incomplete run. An input the role may not select is an error
        in the input, as it is for a table: the privilege error is re-raised and the caller reports `permission_denied`."""
        wanted = {m.oid: m for members in members_by_side.values() for m in members if m.kind in ("r", "p", "v", "m")}
        for attempt in (0, 1):
            held = catalog.held_locks(self.connection)
            missing = [m for oid, m in wanted.items() if oid not in held]
            if not missing:
                return
            if attempt == 1:
                raise Changed()
            for member in missing:
                name = sql.Identifier(member.schema, member.name)
                try:
                    self.connection.execute("SELECT set_config('lock_timeout', %s, true)", ["".join((str(self.remaining_ms()), "ms"))])
                    if member.kind == "m":
                        self.connection.execute(sql.SQL("SELECT 1 FROM {} LIMIT 0").format(name))
                    else:
                        self.connection.execute(sql.SQL("LOCK TABLE {} IN ACCESS SHARE MODE").format(name))
                except (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled, psycopg.errors.DeadlockDetected):
                    raise Timeout() from None
                except (psycopg.errors.UndefinedTable, psycopg.errors.WrongObjectType):
                    raise Changed() from None
                except psycopg.errors.InsufficientPrivilege:
                    if member.oid in inputs:
                        raise
                    raise NotLockable([side for side, members in members_by_side.items() if any(m.oid == member.oid for m in members)]) from None

    def backend_pid(self):
        """This backend's pid as the server reported it inside the transaction (the one `pg_locks` lists): the client's
        `info.backend_pid` is a pooler's own number behind a pooler. Read once, with the settings: a query now would fail in
        a transaction that a cancelled statement aborted, and the counts that prove a difference would be lost."""
        return self.pid

    def validate(self, relations):
        """Before the locks are released: what the engine read is what was recorded. From a second session (a statement of its
        own, a fresh snapshot of the committed catalog) the closure of each recorded oid and the names are read again, and this
        backend's own locks are listed: a relation it locked that no closure holds was read by a data statement and is a child
        attached after the snapshot, and every recorded member must be listed as locked (a list that does not include them means
        the pid or the server is not the one that holds the locks, and an empty list must not pass). While the locks are held a
        change to a locked member cannot commit, so it cannot be made and undone before this looks (decision 0007, item 11)."""
        pid = self.backend_pid()
        with psycopg.connect(self.connection.info.dsn, autocommit=True) as second:
            if (catalog.unrecorded_locks(second, pid, relations) or catalog.missing_locks(second, pid, relations)
                    or not catalog.unchanged(second, relations)):
                raise Changed()

    def explain(self, relations):
        """The counts did not add up to the totals: raise Changed if the validation finds a change of the relations (the cause), and
        return when it finds none (the engine's own counting is then at fault)."""
        self.validate(relations)

    def run(self, statement, params=None, label=None):
        """Execute with the time that remains as this statement's limit; a cancellation is the deadline."""
        milliseconds = self.remaining_ms()
        if label is not None and self.hooks.get("statement"):
            self.hooks["statement"](label)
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

    def section(self, seq, kind, column, source, order, texts, values=None):
        """One kind of example as a numbered, capped branch of the single examples statement."""
        before_value, after_value = values or (sql.SQL("NULL::text"), sql.SQL("NULL::text"))
        return sql.SQL("(SELECT * FROM (SELECT {seq}::int AS s, {kind}::text AS kind, {column}::text AS col, {texts}, "
                       "{vb} AS vb, {va} AS va, row_number() OVER (ORDER BY {order}) AS r FROM {source}) q WHERE r <= %s)").format(
            seq=sql.Literal(seq), kind=sql.Literal(kind), column=sql.Literal(column) if column is not None else sql.SQL("NULL"),
            texts=texts, vb=before_value, va=after_value, order=order, source=source)

    def example_statement(self, counts, changed, show_values):
        """Every kind of example that has rows, from one WITH clause and one pass: (statement, the kind of each branch) or None."""
        n = len(self.key)
        sections, kinds = [], []

        def add(kind, column, source, order, texts, values=None):
            sections.append(self.section(len(sections), kind, column, source, order, texts, values))
            kinds.append(kind)

        for side, other, prefix in (("before", "ak", "bk"), ("after", "bk", "ak")):
            if counts[named("only", side)]:
                add(named("only", side), None, sql.SQL("joined WHERE {} IS NULL").format(ident(other, 0)), self.order(prefix, n), self.texts(prefix, n))
        for side, dup in (("before", "dup_b"), ("after", "dup_a")):
            if counts["duplicate_keys"][side]:
                add(named("duplicate", side), None, sql.Identifier(dup), self.order("k", n), self.texts("k", n))
        for side, relation in (("before", self.before), ("after", self.after)):
            if counts["null_key_rows"][side]:
                selects = join([sql.SQL("{} AS {}").format(self.key_expr(i), ident("s", i)) for i in range(n)])
                source = sql.SQL("(SELECT DISTINCT {selects} FROM {relation} WHERE {nulls}) d").format(selects=selects, relation=relation, nulls=self.any_null())
                order = join([sql.SQL("{} NULLS LAST").format(ident("s", i)) for i in range(n)])
                add(named("null_key", side), None, source, order, self.texts("s", n))
        for i, (name, _) in enumerate(self.compared):
            if changed[name]:
                source = sql.SQL("joined WHERE {both} AND {d}").format(both=self.both(), d=self.differs(i))
                values = (sql.SQL("{}::text").format(ident("bc", i)), sql.SQL("{}::text").format(ident("ac", i))) if show_values else None
                add("changed", name, source, self.order("bk", n), self.texts("bk", n), values)
        if not sections:
            return None
        statement = sql.SQL("{with_clause} {branches} ORDER BY s, r").format(with_clause=self.with_clause(), branches=join(sections, " UNION ALL "))
        return statement, kinds


def not_compared_items(classes, counts):
    items = [{"code": code, "column": name} for name, code in classes.not_compared]
    for side in ("before", "after"):
        if counts["null_key_rows"][side]:
            items.append({"code": "null_key", "side": side})
        if counts["duplicate_keys"][side]:
            items.append({"code": "duplicate_key", "side": side})
    return sort_items(items)


def sort_items(items):
    return sorted(items, key=lambda item: (item["code"], item.get("column") or item.get("side") or "", item.get("class") or ""))


def outcome_of(different, items):
    return ("different", 1) if different else (("incomplete", 2) if items else ("identical", 0))


def record_shell(classes, timed_out):
    return {"timed_out": timed_out, "key": classes.key, "excluded": classes.excluded,
            "schema": {"added": classes.added, "removed": classes.removed, "retyped": classes.retyped, "order_changed": classes.order_changed},
            "columns": {"key": classes.key, "compared": [n for n, _ in classes.compared], "excluded": classes.excluded,
                        "one_side": classes.one_side, "not_compared": [n for n, _ in classes.not_compared]}}


def unfinished_record(classes, reasons, timed_out):
    """A run whose counts cannot be given: the reasons (codes, or items with more than a code), what the schema showed if it
    was read, and nothing the data would say."""
    items = [reason if isinstance(reason, dict) else {"code": reason} for reason in reasons]
    if classes is None:
        shell = {"timed_out": timed_out, "key": None, "excluded": None, "schema": None, "columns": None}
        return {"outcome": "incomplete", "exit": 2, "complete": False, **shell, "rows": None, "changed": None,
                "not_compared": sort_items(items), "examples": None}
    items += [{"code": code, "column": name} for name, code in classes.not_compared]
    different = bool(classes.added or classes.removed or classes.retyped)
    outcome, code = outcome_of(different, items)
    return {"outcome": outcome, "exit": code, "complete": False, **record_shell(classes, timed_out), "rows": None, "changed": None,
            "not_compared": sort_items(items), "examples": None}


def final_record(classes, counts, changed, examples, timed_out):
    """The counts are exact; `examples` is None when the deadline ended the run before they were read (docs section 4)."""
    items = not_compared_items(classes, counts)
    if timed_out:
        items = sort_items(items + [{"code": "timed_out"}])
    different = bool(classes.added or classes.removed or classes.retyped or counts["only_before"] or counts["only_after"] or any(changed.values()))
    outcome, code = outcome_of(different, items)
    return {"outcome": outcome, "exit": code, "complete": not items, **record_shell(classes, timed_out), "rows": counts,
            "changed": changed, "not_compared": items, "examples": examples}


def read_counts(session, plan, totals_before, totals_after):
    row = session.run(plan.counts(), label="counts")[0]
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
    return counts, {name: per_column[i] for i, (name, _) in enumerate(plan.compared)}


def read_examples(session, plan, counts, changed, cap, show_values):
    examples = {"only_before": [], "only_after": [], "duplicate_before": [], "duplicate_after": [], "null_key_before": [],
                "null_key_after": [], "changed": {name: [] for name in changed}}
    values = {}
    built = plan.example_statement(counts, changed, show_values) if cap > 0 else None
    if built:
        statement, kinds = built
        key_count = len(plan.key)
        # a null-key list holds distinct tuples, not rows: one more than the cap lets the report tell a cut from a whole list
        limits = [cap + 1 if kind.startswith("null_key") else cap for kind in kinds]
        for row in session.run(statement, limits, label="examples"):
            kind, column, key = row[1], row[2], list(row[3:3 + key_count])
            if kind == "changed":
                examples["changed"][column].append(key)
                if show_values:
                    values.setdefault(column, []).append({"key": key, "before": row[3 + key_count], "after": row[4 + key_count]})
            else:
                examples[kind].append(key)
    if show_values:
        examples["changed_values"] = values
    return examples


def execute(session, connection, before, after, key, exclude, cap, show_values, hooks):
    """The transaction: (record, classes, the relations as read). Raises Timeout/Changed only before the schema is known."""
    classes = counts = None
    timed_out = False
    relations = []
    try:
        probed = []
        for role, name in (("before", before), ("after", after)):
            found = catalog.probe(connection, name[0], name[1])
            if found is None:
                raise EngineError(role, "relation_not_found")
            probed.append(found)
        session.lock([sql.Identifier(*name) for name, (_, kind) in zip((before, after), probed) if kind != "m"])
        session.settings()
        relation_before = catalog.read_relation(connection, before[0], before[1], role="before")
        relation_after = catalog.read_relation(connection, after[0], after[1], role="after")
        relations = [relation_before, relation_after]
        for relation in relations:
            relation.closure = catalog.read_closure(connection, relation.oid)
        session.oids = [m.oid for relation in relations for m in relation.closure.members]
        classes = rules.classify(relation_before, relation_after, list(key), list(exclude))
        if hooks.get("after_catalog"):
            hooks["after_catalog"]()
        opaque = [{"code": "opaque_dependency", "side": side, "class": kind}
                  for side, relation in (("before", relation_before), ("after", relation_after)) for kind in relation.closure.opaque]
        if opaque:
            return unfinished_record(classes, opaque, False), classes, relations
        session.hold({"before": relation_before.closure.members, "after": relation_after.closure.members},
                     inputs={relation_before.oid, relation_after.oid})
        if hooks.get("after_lock"):
            hooks["after_lock"]()
        plan = Plan(before, after, classes)
        totals_before = session.run(plan.totals(plan.before), label="totals")[0]
        totals_after = session.run(plan.totals(plan.after), label="totals")[0]
        try:
            counts, changed = read_counts(session, plan, totals_before, totals_after)
        except EngineError as error:
            # The counts do not add up to the totals. ATTACH PARTITION is not MVCC-safe: a query of the parent inside an open snapshot
            # sees a partition attached after it, so the totals and the counts can disagree. The validation under the locks says whether
            # a relation changed: if it did, that is the cause (relation_changed, exit 2); if not, the engine counted wrongly and the
            # error stands (decision 0009, "Found by the closing run").
            if (error.role, error.code) != ("engine", "partition_mismatch"):
                raise
            session.explain(relations)
            raise
        timed_out = False
        # A statement the server cancels aborts the transaction, and an aborted transaction has already released its locks: the
        # validation below could not certify anything. The examples run in a savepoint; the rollback to it keeps the locks and
        # the snapshot the counts were read under (those were taken before it), and only the examples are given up.
        connection.execute("SAVEPOINT examples")
        try:
            examples = read_examples(session, plan, counts, changed, cap, show_values)
        except Timeout:
            examples, timed_out = None, True
            connection.execute("ROLLBACK TO SAVEPOINT examples")
        if hooks.get("before_validation"):
            hooks["before_validation"]()
        session.validate(relations)
        return final_record(classes, counts, changed, examples, timed_out), classes, relations
    except Timeout:
        return unfinished_record(classes, ["timed_out"], True), classes, relations
    except Changed:
        return unfinished_record(classes, ["relation_changed"] + (["timed_out"] if timed_out else []), timed_out), classes, relations
    except NotLockable as error:
        return unfinished_record(classes, [{"code": "opaque_dependency", "side": side, "class": "not_lockable"} for side in error.sides], False), classes, relations


def compare(connection, before, after, key, exclude=(), max_examples=DEFAULT_EXAMPLES, timeout=DEFAULT_TIMEOUT, show_values=False,
            _hooks=None):
    """The diff record of two relations ((schema, name) each) on `key`, read in one snapshot as the connection's role.

    The connection must be in autocommit mode: the engine begins and ends its own transaction. `exclude` names columns left out
    of the value comparison, `max_examples` caps each kind of example (0 gives counts only), `timeout` is a deadline in seconds
    for the whole run, and `show_values` adds the before and after values of changed examples."""
    if not connection.autocommit:
        raise EngineError("connection", "autocommit_required")
    hooks = _hooks or {}
    session = Session(connection, timeout, hooks)
    try:
        record, classes, relations = execute(session, connection, before, after, key, exclude, max_examples, show_values, hooks)
        return record
    except EngineError:
        raise
    except psycopg.errors.InsufficientPrivilege:
        # PostgreSQL gives row-level security and a missing privilege the same SQLSTATE: the catalog tells them apart
        session.finish()
        raise EngineError("database", "row_security" if catalog.has_row_security(connection, session.oids) else "permission_denied") from None
    except psycopg.Error:
        raise EngineError("database", "database_error") from None
    finally:
        session.finish()
