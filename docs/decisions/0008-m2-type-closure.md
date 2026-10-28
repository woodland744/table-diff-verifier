# 0008: M2 review round 5 (the types a view's rule reaches)

Status: accepted for M2. Supersedes the type part of decision 0007 item 12 (round 4).

## Finding

Round 4 skipped `:vartype` for the `type` class (a plain column of a user type "is not opaque: such columns are not compared")
and matched reg types by name (`regclass`, not `_regclass`). That holds for a table. Inside a **view** a value of any type can be
turned into compared text by an I/O coercion (`CoerceViaIO`, which has no function oid and whose `:resulttype` is `text`), and the
type's output function then reads the live catalog, not the snapshot: `enum_out` reads `pg_enum`, `regclassout` reads `pg_class`.
Reproduced by the reviewer with a forced hook: an enum label renamed, and a regclass[] column's relations renamed, between the
snapshot and the data statements gave `identical`, `complete` for relations that differ in every committed state. Four rounds had
patched this read path one case at a time; this round replaces the cases with a rule.

## Decisions

1. **Resolve every type the rule reaches.** The roots are every field of the stored rule that holds a type (a name ending in
   `type` or `typeid`: `:vartype`, `:consttype`, `:resulttype`, `:funcresulttype`, `:aggtype`, `:casetype`, `:coalescetype`,
   `:row_typeid`, `:array_typeid`, ...; a name ending in `types` holding `(o ...)`: `:aggargtypes`, `:funccoltypes`; `typmod`
   fields are not types). From the roots the set is closed in SQL (`reached`): a domain to its base type, an array to its element
   type, a range or multirange to its subtype, a composite to the types of its attributes. `:vartype` is included.
2. **A type is transparent or the view is opaque.** Transparent: a domain, composite or array (a container: its parts are in
   the set and are judged on their own), or a `pg_catalog` base, pseudo, range or multirange type whose `typinput` and `typoutput`
   are each immutable or named in `catalog.AUDITED_IO`. Everything else is opaque, class `type`: enums, user base types, ranges
   over user subtypes, `money`, `aclitem`, `xml`, the polymorphic pseudo-types. The previous per-field rule stays as an extra
   (a non-`vartype` root outside `pg_catalog` is `type` even when it is a domain over a builtin: a domain constraint is code).
3. **`reg*` types are matched by oid** (`catalog.reg_oids`, resolved in `pg_catalog` with `to_regtype`), wherever they are
   reached, so `regclass[]`, a domain over it and a composite with a regclass attribute are `reg_type`.
4. **Audited stable I/O** (`AUDITED_IO`): the date and time family (`date`, `time`, `timetz`, `timestamp`, `timestamptz`,
   `interval`), stable only through `TimeZone`, `DateStyle`, `IntervalStyle`, `timezone_abbreviations` and `array_nulls`, which the engine pins (the last two were not pinned in round 5 and the sentence was wrong as written; corrected in round 6, decision 0009 item 5); and the container
   functions (`array`, `record`, `range`, `multirange`), which only call the element type's functions, and the elements are in
   the set. `byteaout` is immutable and needs no entry. `tests/test_types.py::test_the_pg_catalog_types_that_are_not_transparent_are_the_ones_audited`
   pins, for the pinned PostgreSQL, the 21 `pg_catalog` types that are not transparent and the 19 that are transparent only
   through the audit, so a new type or a changed volatility fails a test and is judged.
5. **Cost, stated and tested.** A view over a table with an enum column is incomplete (`type`) even if it only passes the column
   through: the rule cannot tell that from a coercion to text. A table with an enum column is read as before (not compared,
   `unsupported_type`). A view over system relations now also reports `type` (`aclitem` columns of `pg_class`); its expected
   class list is pinned exactly.
6. **Own-locks check fails closed.** `Session.validate` reads the pid with `SELECT pg_backend_pid()` inside the transaction (the
   client's `info.backend_pid` is a pooler's own number) and `catalog.missing_locks` requires that the second session sees an
   `AccessShareLock` of that pid on every recorded member that can be locked; a list that is empty or wrong is
   `relation_changed`. Section 7 row 18.
7. **An input the role cannot select is `permission_denied`, whatever its kind** (round 4 gave `not_lockable` for a
   materialized-view input and `permission_denied` for a table). Only a member read through a view stays `not_lockable`.
8. **Exact pins.** The class lists in `tests/test_trust.py` and `tests/test_closure.py` are compared exactly (they were
   subset checks); the exact lists were first taken from a run and then each explained: `to_regclass` is `reg_type` and
   `stable_function` (its argument is converted by a `regclass` cast), a view over a function returning a user composite is
   `function` and `type`, a `pg_stat` view reaches `aclitem` through `pg_class`. The control runner (`scripts/controls.sh`) now
   also fails a control whose pytest output shows a crash type (`KeyError`, `IndexError`, `TypeError`, `AttributeError`,
   `NameError`, `UnboundLocalError`) instead of an assertion.
9. **Test order.** `tests/test_types.py` was committed first and run against the round-4 engine: `m2-r5-red-first.log` (15 failed,
   among them both reproduced inputs failing with `identical`/`complete` after their final-state assertions held). Two of the
   fifteen fail for want of the new function (`missing_locks`, `pg_catalog_types`), not for behaviour.
10. **Documentation.** Rules section 7, the "Types" bullet, rows 9, 14 and 17 reworded, row 18 added; the pinned table in
    `tests/test_rules_section7.py` follows. Row 14 and the text after the list say that a PostgreSQL 18 virtual generated column
    is computed on read and why it is still safe (immutable builtins over the row; `ALTER ... SET EXPRESSION` takes `ACCESS
    EXCLUSIVE`).

## Not done, on purpose (v0.1.1 follow-ups; the reviewer rated them P3)

- The second connection of `validate` has no `connect_timeout` and is not bounded by the run's deadline.
- `validate` needs the password from `PGPASSFILE` or the environment (`info.dsn` has none). A library caller who passes
  `password=` gets `database_error` on every run; this is recorded only in decision 0007 item 14. The README and the
  `compare()` docstring must say it, or the second connection should be built from the caller's own parameters.
- The multi-host dsn case: the second connection may reach another server than the first (the lock check now fails closed
  there, but the cost is a refused run, not a clear message).
- The class `type` merges "user type" and "stable pg_catalog type" (`money`, `aclitem`, `xml`); a finer class would help a user
  decide what to change in a view.
- Not exercised: a non-English `lc_messages`, foreign tables, `REFRESH ... CONCURRENTLY` (as in decision 0007).
