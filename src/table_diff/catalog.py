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
         (SELECT pg_catalog.array_agg(i.inhrelid::pg_catalog.int8 ORDER BY i.inhrelid) FROM pg_catalog.pg_inherits i WHERE i.inhparent = c.oid),
         (SELECT pg_catalog.md5(pg_catalog.string_agg(a.attnum::pg_catalog.text || ':' || a.attname::pg_catalog.text || ':'
                                                       || a.atttypid::pg_catalog.text || ':' || a.atttypmod::pg_catalog.text, ',' ORDER BY a.attnum))
            FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped)
    FROM members m JOIN pg_catalog.pg_class c ON c.oid = m.oid JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
   ORDER BY c.oid"""))

# The node kinds and fields of a stored rule that the engine has audited (decision 0009; PostgreSQL 18.6). A rule is read only if
# every `{TAG` in its text is in ALLOWED_TAGS and every `:field` is in ALLOWED_FIELDS; anything else (a node kind or a field that
# is new in a later release, JSON_VALUE and the other SQL/JSON nodes, XML, TABLESAMPLE) makes the view incomplete (`unparsed_rule`)
# until it is audited. The fields that carry an oid are the ones the scans below judge: types (the roots), functions, operators,
# relations; the collation fields carry the oid of a collation, whose behaviour does not change while a view depends on it.
ALLOWED_TAGS = frozenset({
    # the query and its range table
    "QUERY", "RANGETBLENTRY", "RANGETBLREF", "RANGETBLFUNCTION", "RTEPERMISSIONINFO", "ALIAS", "FROMEXPR", "JOINEXPR", "TARGETENTRY",
    "SORTGROUPCLAUSE", "WINDOWCLAUSE", "SETOPERATIONSTMT", "COMMONTABLEEXPR", "GROUPINGSET",
    # expressions
    "VAR", "CONST", "PARAM", "FUNCEXPR", "OPEXPR", "DISTINCTEXPR", "NULLIFEXPR", "SCALARARRAYOPEXPR", "BOOLEXPR", "SUBLINK", "AGGREF",
    "WINDOWFUNC", "SUBSCRIPTINGREF", "RELABELTYPE", "COERCEVIAIO", "ARRAYCOERCEEXPR", "COLLATEEXPR", "CASEEXPR",
    "CASEWHEN", "CASETESTEXPR", "ARRAYEXPR", "ROWEXPR", "ROWCOMPAREEXPR", "COALESCEEXPR", "MINMAXEXPR", "SQLVALUEFUNCTION", "NULLTEST",
    "BOOLEANTEST", "COERCETODOMAIN", "FIELDSELECT",
})
# Explicitly refused: seen in the catalog or the corpus and judged not safe (or not audited): the SQL/JSON and XML nodes, a table
# sample. They are not on ALLOWED_TAGS, so a rule with one is unparsed; the list only makes the pin test say what was decided.
REFUSED_TAGS = frozenset({"JSONBEHAVIOR", "JSONCONSTRUCTOREXPR", "JSONEXPR", "JSONFORMAT", "JSONISPREDICATE", "JSONRETURNING", "JSONTABLEPATH",
                          "JSONTABLEPATHSCAN", "TABLEFUNC", "TABLESAMPLECLAUSE", "XMLEXPR"})
ALLOWED_FIELDS = frozenset({
    "agglevelsup", "aggargtypes", "aggcollid", "aggdirectargs", "aggdistinct", "aggfilter", "aggfnoid", "aggkind", "aggno", "aggorder",
    "aggpresorted", "aggsplit", "aggstar", "aggtransno", "aggtranstype", "aggtype", "aggvariadic", "alias", "aliasname", "all", "arg",
    "argisrow", "args", "array_collid", "array_typeid", "boolop", "booltesttype", "canSetTag", "casecollid", "casetype", "checkAsUser",
    "coalescecollid", "coalescetype", "coerceformat", "coercionformat", "colCollations", "colTypes", "colTypmods", "colcollations",
    "collation", "colnames", "coltypes", "coltypmods", "commandType", "constbyval", "constcollid", "constisnull", "constlen",
    "constraintDeps", "consttype", "consttypmod", "constvalue", "copiedOrder", "cteList", "defresult", "distinctClause", "element_typeid",
    "elements", "elemexpr", "endInRangeFunc", "endOffset", "eqop", "eref", "expr", "fieldnum", "frameOptions", "fromlist", "funccolcollations",
    "funccolcount", "funccollid", "funccolnames", "funccoltypes", "funccoltypmods", "funcexpr", "funcformat", "funcid", "funcordinality",
    "funcparams", "funcresulttype", "funcretset", "functions", "funcvariadic", "groupClause", "groupClauses", "groupDistinct", "groupexprs",
    "groupingSets", "hasAggs", "hasDistinctOn", "hasForUpdate", "hasGroupRTE", "hasModifyingCTE", "hasRecursive", "hasRowSecurity",
    "hasSubLinks", "hasTargetSRFs", "hasWindowFuncs", "hashable", "hashfuncid", "havingQual", "inFromCl", "inRangeAsc", "inRangeColl",
    "inRangeNullsFirst", "inh", "inputcollid", "insertedCols", "isNatural", "isReturn", "join_using_alias", "joinaliasvars", "joinleftcols",
    "joinmergedcols", "joinrightcols", "jointree", "jointype", "larg", "lateral", "limitCount", "limitOffset", "limitOption", "list_end",
    "list_start", "location", "mergeActionList", "mergeJoinCondition", "mergeTargetRelation", "minmaxcollid", "minmaxtype", "multidims",
    "name", "negfuncid", "nulls_first", "nulltesttype", "onConflict", "op", "opcollid", "operName", "opfuncid", "opno", "opnos",
    "opresulttype", "opretset", "orderClause", "override", "paramcollid", "paramid", "paramkind", "paramtype", "paramtypmod",
    "partitionClause", "perminfoindex", "quals", "querySource", "rarg", "refassgnexpr", "refcollid", "refcontainertype", "refelemtype",
    "refexpr", "reflowerindexpr", "refname", "refrestype", "reftypmod", "refupperindexpr", "relabelformat", "relid", "relkind", "rellockmode",
    "requiredPerms", "resjunk", "resname", "resno", "resorigcol", "resorigtbl", "ressortgroupref", "result", "resultRelation",
    "resultcollid", "resulttype", "resulttypmod", "returningList", "returningNewAlias", "returningOldAlias", "reverse_sort", "rowMarks",
    "row_format", "row_typeid", "rtable", "rtekind", "rteperminfos", "rtindex", "runCondition", "securityQuals",
    "security_barrier", "selectedCols", "setOperations", "sortClause", "sortop", "startInRangeFunc", "startOffset", "stmt_len",
    "stmt_location", "subLinkId", "subLinkType", "subquery", "subselect", "tablesample", "targetList", "testexpr", "tleSortGroupRef", "type",
    "typeId", "typeMod", "typmod", "updatedCols", "useOr", "usingClause", "utilityStmt", "values_lists", "varattno", "varattnosyn",
    "varcollid", "varlevelsup", "varno", "varnosyn", "varnullingrels", "varreturningtype", "vartype", "vartypmod", "winagg", "wincollid",
    "windowClause", "winfnoid", "winref", "winstar", "wintype", "withCheckOptions",
    "aliascolnames", "content", "kind", "collOid", "cmptype", "inputcollids", "largs", "rargs", "opfamilies",
    "ctename", "ctematerialized", "ctequery", "cterecursive", "cterefcount", "ctecolnames", "ctecoltypes", "ctecoltypmods", "ctecolcollations",
    "cycle_clause", "search_clause", "ctelevelsup", "self_reference",
})
REFUSED_FIELDS = frozenset({
    "absent_on_null", "arg_names", "btype", "child", "coerce", "coercion", "colMax", "colMin", "coldefexprs", "colexprs", "column_name",
    "colvalexprs", "docexpr", "encoding", "errorOnError", "format", "format_type", "formatted_expr", "func", "functype", "indent",
    "item_type", "named_args", "notnulls", "ns_names", "ns_uris", "omit_quotes", "on_empty", "on_error", "ordinalitycol", "passing_names",
    "passing_values", "passingvalexprs", "path", "path_spec", "plan", "repeatable", "returning", "rowexpr", "tablefunc", "tsmhandler",
    "typid", "unique", "unique_keys", "use_io_coercion", "use_json_coercion", "value", "wrapper", "xmloption"})
UNKNOWN_NODES = r"""WITH t(x) AS (SELECT %s::pg_catalog.text) SELECT
    EXISTS (SELECT 1 FROM t, pg_catalog.regexp_matches(t.x, '\{([A-Z_]+)', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]))
    OR EXISTS (SELECT 1 FROM t, pg_catalog.regexp_matches(t.x, ':([A-Za-z_]+) ', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]))"""
VOCABULARY = r"""SELECT 'tag', m[1] FROM pg_catalog.pg_rewrite w, pg_catalog.regexp_matches(w.ev_action::pg_catalog.text, '\{([A-Z_]+)', 'g') AS m
  UNION SELECT 'field', m[1] FROM pg_catalog.pg_rewrite w, pg_catalog.regexp_matches(w.ev_action::pg_catalog.text, ':([A-Za-z_]+) ', 'g') AS m"""

# What a view calls is read from its stored rule, and only what is known to be transparent is transparent (decision 0007):
#  - a function is transparent if it is in pg_catalog and immutable, or is one of TRUSTED_NON_IMMUTABLE;
#  - an operator is transparent if it is in pg_catalog and its function is transparent;
#  - a cast to a reg* type reads the live catalog, a cast to a type outside pg_catalog may run its own code;
#  - a member is readable only if it is a plain table, a partitioned table, a view or a materialized view outside the system schemas;
#  - the relations a rule names (`:relid`) are checked too, because pg_depend has no entry for a pinned object: a view over
#    pg_class has no edge to it in the closure;
#  - a rule whose text does not have the shape the scan assumes is opaque (counts of node kinds equal counts of the field read).
# Builtins have no pg_depend entry (they are pinned), so the oids are read from the rule text.
TRUSTED_NON_IMMUTABLE = {
    # each is stable, and its value is fixed for the transaction under the settings the engine pins (TimeZone, DateStyle) and the
    # transaction's start time; nothing else (no catalog, no statistics, no other session) enters it. Reasons: decision 0007.
    "now()": "s",
    "transaction_timestamp()": "s",
    "date(timestamp with time zone)": "s",
    "date_trunc(text, timestamp with time zone)": "s",
    "date_part(text, timestamp with time zone)": "s",
    "extract(text, timestamp with time zone)": "s",
    "timestamp(timestamp with time zone)": "s",
    "timestamptz(date)": "s",
    "timestamptz(timestamp without time zone)": "s",
    "time(timestamp with time zone)": "s",
}
RULES = r"""
  , rules0 AS (SELECT m.oid AS rel, r.ev_action::pg_catalog.text AS t
      FROM members m JOIN pg_catalog.pg_class v ON v.oid = m.oid AND v.relkind = 'v'
      JOIN pg_catalog.pg_rewrite r ON r.ev_class = m.oid),
  rules AS (SELECT rel, t,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, '\{FUNCEXPR ', 'g')) AS n_func,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, ':funcid ', 'g')) AS f_func,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, '\{(?:OPEXPR|DISTINCTEXPR|NULLIFEXPR|SCALARARRAYOPEXPR) ', 'g')) AS n_op,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, ':opfuncid ', 'g')) AS f_op,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, '\{AGGREF ', 'g')) AS n_agg,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, ':aggfnoid ', 'g')) AS f_agg,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, '\{WINDOWFUNC ', 'g')) AS n_win,
      (SELECT pg_catalog.count(*) FROM pg_catalog.regexp_matches(t, ':winfnoid ', 'g')) AS f_win,
      EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(t, ':([A-Za-z_]*(?:func|proc|handler|fnoid|opno|sortop|eqop)[A-Za-z_]*) ([^ ]*)', 'gi') AS g(y)
               WHERE pg_catalog.lower((g.y)[1]) <> ALL(ARRAY['funcid', 'funcresulttype', 'funcformat', 'funcvariadic', 'funccollid', 'funcexpr',
                 'funcordinality', 'funccolnames', 'funccoltypes', 'funccoltypmods', 'funccolcollations', 'funcretset', 'haswindowfuncs', 'funccolcount', 'funcparams', 'functions', 'hashfuncid', 'negfuncid',
                 'winfnoid', 'aggfnoid', 'opfuncid', 'opno', 'opnos', 'sortop', 'eqop', 'startinrangefunc', 'endinrangefunc'])
                  OR (pg_catalog.lower((g.y)[1]) IN ('startinrangefunc', 'endinrangefunc') AND (g.y)[2] <> '0')) AS unknown_field
      FROM rules0)"""
RULE_SHAPES = "".join((CLOSURE_MEMBERS, RULES, r"""
  SELECT 'funcid', COALESCE(pg_catalog.sum(n_func), 0)::pg_catalog.int8, COALESCE(pg_catalog.sum(f_func), 0)::pg_catalog.int8 FROM rules
  UNION ALL SELECT 'opfuncid', COALESCE(pg_catalog.sum(n_op), 0)::pg_catalog.int8, COALESCE(pg_catalog.sum(f_op), 0)::pg_catalog.int8 FROM rules
  UNION ALL SELECT 'aggfnoid', COALESCE(pg_catalog.sum(n_agg), 0)::pg_catalog.int8, COALESCE(pg_catalog.sum(f_agg), 0)::pg_catalog.int8 FROM rules
  UNION ALL SELECT 'winfnoid', COALESCE(pg_catalog.sum(n_win), 0)::pg_catalog.int8, COALESCE(pg_catalog.sum(f_win), 0)::pg_catalog.int8 FROM rules"""))
REG_TYPES = ("regclass", "regtype", "regproc", "regprocedure", "regoper", "regoperator", "regconfig", "regdictionary", "regnamespace",
             "regrole", "regcollation")
# The input and output functions that are not immutable and yet are fixed for the transaction under the settings the engine pins
# (TimeZone = UTC, DateStyle, IntervalStyle; nothing else enters them), or that only hand each element to the
# element type's own functions (array, record, range, multirange): the elements are resolved and checked on their own.
AUDITED_IO = frozenset({
    "date_in", "date_out", "time_in", "time_out", "timetz_in", "timetz_out", "timestamp_in", "timestamp_out",
    "timestamptz_in", "timestamptz_out", "interval_in", "interval_out",
    "array_in", "array_out", "record_in", "record_out", "range_in", "range_out", "multirange_in", "multirange_out",
})
# A type is transparent (its value is read as stored and its text form does not read the catalog or the session) if
#  - it is a domain, a composite or an array: a container, whose parts are resolved and judged on their own; or
#  - it is a pg_catalog type whose input and output functions are each immutable or on AUDITED_IO.
# An enum, a user base type, a range of a user subtype, and the stable-output pg_catalog types (money, aclitem, xml, the reg*
# family) are not. `ty` is the pg_type row; one %s: the audited names.
TRANSPARENT_TYPE = """(ty.typtype IN ('d', 'c') OR (ty.typcategory = 'A' AND ty.typinput = 'pg_catalog.array_in'::pg_catalog.regproc)
      OR (ty.typnamespace = 'pg_catalog'::pg_catalog.regnamespace AND ty.typtype IN ('b', 'p', 'r', 'm')
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_proc p WHERE p.oid IN (ty.typinput, ty.typoutput)
                          AND p.provolatile <> 'i' AND p.proname::pg_catalog.text <> ALL(%s::pg_catalog.text[]))))"""
TYPE_CTES = r"""typeroots AS (
    -- every field of the rule that holds a type: `:vartype`, `:consttype`, `:resulttype`, `:casetype`, `:row_typeid`, ... and the
    -- lists (`:aggargtypes (o 25 23)`); a field that merely ends in `typmod` is not one
    SELECT pg_catalog.lower((f.x)[1]) AS field, (f.x)[2]::pg_catalog.oid AS oid FROM rules CROSS JOIN LATERAL
      pg_catalog.regexp_matches(rules.t, ':([A-Za-z_]*(?:type|typeid)) ([0-9]+)', 'gi') AS f(x)
    UNION
    SELECT pg_catalog.lower((f.x)[1]), u.o::pg_catalog.oid FROM rules CROSS JOIN LATERAL
      pg_catalog.regexp_matches(rules.t, ':([A-Za-z_]*types) \(o ([0-9 ]+)\)', 'gi') AS f(x)
      CROSS JOIN LATERAL pg_catalog.unnest(pg_catalog.string_to_array((f.x)[2], ' ')) AS u(o)
  ), reached(oid) AS (
    -- the roots and, recursively, what a value of such a type contains: a domain's base type, an array's element, a range's
    -- subtype, a composite's attribute types
    SELECT oid FROM typeroots
    UNION
    SELECT c.child FROM reached r JOIN pg_catalog.pg_type t ON t.oid = r.oid CROSS JOIN LATERAL (
        SELECT t.typbasetype WHERE t.typtype = 'd'
        UNION ALL SELECT t.typelem WHERE t.typcategory = 'A' AND t.typelem <> 0
        UNION ALL SELECT g.rngsubtype FROM pg_catalog.pg_range g WHERE g.rngtypid = t.oid OR g.rngmultitypid = t.oid
        UNION ALL SELECT a.atttypid FROM pg_catalog.pg_attribute a WHERE t.typtype = 'c' AND a.attrelid = t.typrelid AND a.attnum > 0 AND NOT a.attisdropped
      ) AS c(child) WHERE c.child <> 0
"""
OPAQUE = "".join((CLOSURE_MEMBERS, RULES, r"""
  , regs(oid) AS (SELECT pg_catalog.unnest(%s::pg_catalog.int8[])::pg_catalog.oid),
  operators AS (
    SELECT (f.x)[1]::pg_catalog.oid AS oid FROM rules CROSS JOIN LATERAL
      pg_catalog.regexp_matches(rules.t, ':(?:opno|sortop|eqop) ([0-9]+)', 'g') AS f(x)
    UNION
    SELECT u.op::pg_catalog.oid FROM rules CROSS JOIN LATERAL pg_catalog.regexp_matches(rules.t, ':opnos \(o ([0-9 ]+)\)', 'g') AS f(x)
      CROSS JOIN LATERAL pg_catalog.unnest(pg_catalog.string_to_array((f.x)[1], ' ')) AS u(op)
  ), procs AS (
    SELECT (f.x)[1]::pg_catalog.oid AS oid FROM rules CROSS JOIN LATERAL
      pg_catalog.regexp_matches(rules.t, ':(?:funcid|aggfnoid|opfuncid|winfnoid|hashfuncid|negfuncid) ([0-9]+)', 'g') AS f(x)
    UNION
    SELECT o.oprcode::pg_catalog.oid FROM operators JOIN pg_catalog.pg_operator o ON o.oid = operators.oid
  ), """, TYPE_CTES, r"""
  )
  SELECT DISTINCT cls FROM (
    SELECT CASE WHEN p.pronamespace <> 'pg_catalog'::pg_catalog.regnamespace THEN 'function'
                WHEN p.provolatile = 'i' THEN NULL
                WHEN p.proname::pg_catalog.text || '(' || pg_catalog.pg_get_function_identity_arguments(p.oid) || ')' = ANY(%s::pg_catalog.text[]) THEN NULL
                WHEN p.provolatile = 'v' THEN 'volatile_function' ELSE 'stable_function' END AS cls
      FROM procs JOIN pg_catalog.pg_proc p ON p.oid = procs.oid
    UNION ALL
    SELECT 'operator' FROM operators JOIN pg_catalog.pg_operator o ON o.oid = operators.oid
      WHERE o.oprnamespace <> 'pg_catalog'::pg_catalog.regnamespace
    UNION ALL
    SELECT 'reg_type' FROM reached r WHERE r.oid IN (SELECT oid FROM regs)
    UNION ALL
    SELECT 'type' FROM typeroots t JOIN pg_catalog.pg_type ty ON ty.oid = t.oid
      WHERE t.field <> 'vartype' AND ty.typnamespace <> 'pg_catalog'::pg_catalog.regnamespace
    UNION ALL
    SELECT 'type' FROM reached r JOIN pg_catalog.pg_type ty ON ty.oid = r.oid
      WHERE ty.oid NOT IN (SELECT oid FROM regs) AND NOT """, TRANSPARENT_TYPE, r"""
    UNION ALL
    SELECT 'relkind_' || c.relkind::pg_catalog.text FROM members m JOIN pg_catalog.pg_class c ON c.oid = m.oid
      WHERE c.relkind NOT IN ('r', 'p', 'v', 'm')
    UNION ALL
    SELECT 'system_relation' FROM members m JOIN pg_catalog.pg_class c ON c.oid = m.oid JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'information_schema' OR n.nspname LIKE 'pg\_%%'
    UNION ALL
    SELECT CASE WHEN c.relkind NOT IN ('r', 'p', 'v', 'm') THEN 'relkind_' || c.relkind::pg_catalog.text
                WHEN n.nspname = 'information_schema' OR n.nspname LIKE 'pg\_%%' THEN 'system_relation' END
      FROM rules CROSS JOIN LATERAL pg_catalog.regexp_matches(rules.t, ':relid ([0-9]+)', 'g') AS f(x)
      JOIN pg_catalog.pg_class c ON c.oid = (f.x)[1]::pg_catalog.oid JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    UNION ALL
    SELECT 'unparsed_rule' FROM rules WHERE n_func <> f_func OR n_op <> f_op OR n_agg <> f_agg OR n_win <> f_win OR unknown_field
    UNION ALL
    SELECT 'unparsed_rule' FROM rules r WHERE
      EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(r.t, '\{([A-Z_]+)', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]))
      OR EXISTS (SELECT 1 FROM pg_catalog.regexp_matches(r.t, ':([A-Za-z_]+) ', 'g') AS m WHERE (m)[1] <> ALL(%s::pg_catalog.text[]))
  ) q WHERE cls IS NOT NULL ORDER BY 1"""))
REG_OIDS = "SELECT pg_catalog.to_regtype('pg_catalog.' || n)::pg_catalog.int8 FROM pg_catalog.unnest(%s::pg_catalog.text[]) AS n"
CATALOG_TYPES = "".join(("SELECT ty.typname::pg_catalog.text FROM pg_catalog.pg_type ty WHERE ty.typnamespace = 'pg_catalog'::pg_catalog.regnamespace AND ",
                         TRANSPARENT_TYPE, " = %s ORDER BY 1"))
COMPOSITES = "".join((CLOSURE_MEMBERS, RULES, ", ", TYPE_CTES, r"""
  )
  SELECT ty.oid::pg_catalog.int8,
         pg_catalog.md5(COALESCE((SELECT pg_catalog.string_agg(a.attnum::pg_catalog.text || ':' || a.attname::pg_catalog.text || ':'
                                    || a.atttypid::pg_catalog.text || ':' || a.atttypmod::pg_catalog.text || ':' || a.attisdropped::pg_catalog.text
                                    || ':' || a.xmin::pg_catalog.text, ',' ORDER BY a.attnum)
                                   FROM pg_catalog.pg_attribute a WHERE a.attrelid = ty.typrelid AND a.attnum > 0), ''))
    FROM reached r JOIN pg_catalog.pg_type ty ON ty.oid = r.oid WHERE ty.typtype = 'c' ORDER BY 1"""))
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
    columns: str | None


@dataclass(frozen=True)
class Closure:
    members: tuple          # Member, ordered by oid
    opaque: tuple           # classes of what the engine cannot see through: 'function', 'volatile_function', 'relkind_f', ...
    composites: tuple = ()  # (oid, fingerprint) of every composite type the rules reach: its shape is read live by record_out


def read_closure(connection, oid, tags=None, fields=None):
    """The read closure of a relation as the statement's snapshot sees it. `tags` and `fields` are the node kinds and field names
    the rules may contain (the audited lists unless a test narrows them)."""
    members = tuple(Member(row[0], row[1], row[2], row[3], row[4], row[5], tuple(row[6] or ()), row[7]) for row in
                    connection.execute(CLOSURE, [oid]).fetchall())
    params = [oid, list(reg_oids(connection)), sorted(TRUSTED_NON_IMMUTABLE), sorted(AUDITED_IO),
              sorted(ALLOWED_TAGS if tags is None else tags), sorted(ALLOWED_FIELDS if fields is None else fields)]
    opaque = tuple(row[0] for row in connection.execute(OPAQUE, params).fetchall())
    composites = tuple((row[0], row[1]) for row in connection.execute(COMPOSITES, [oid]).fetchall())
    return Closure(members, opaque, composites)


def rule_vocabulary(connection):
    """(tags, fields): every node tag and field name in the stored rules of this database, for the pin tests."""
    rows = connection.execute(VOCABULARY).fetchall()
    return sorted(row[1] for row in rows if row[0] == "tag"), sorted(row[1] for row in rows if row[0] == "field")


def reg_oids(connection):
    """The oids of the reg* types, resolved in pg_catalog (never matched by the name a type happens to have)."""
    return tuple(row[0] for row in connection.execute(REG_OIDS, [list(REG_TYPES)]).fetchall() if row[0] is not None)


def pg_catalog_types(connection, transparent):
    """The pg_catalog types that are (or are not) transparent, for the audit test that pins them."""
    return connection.execute(CATALOG_TYPES, [sorted(AUDITED_IO), transparent]).fetchall()


def has_row_security(connection, oids):
    """True when any of these relations has row-level security enabled or forced (read from the catalog, so it does not depend
    on the language of an error message)."""
    if not oids:
        return False
    return bool(connection.execute(ROW_SECURITY, [list(oids)]).fetchone()[0])


UNRECORDED_LOCKS = """SELECT l.relation::pg_catalog.int8, c.relkind::pg_catalog.text, n.nspname
    FROM pg_catalog.pg_locks l LEFT JOIN pg_catalog.pg_class c ON c.oid = l.relation
    LEFT JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
   WHERE l.pid = %s AND l.locktype = 'relation' AND l.database = (SELECT oid FROM pg_catalog.pg_database WHERE datname = pg_catalog.current_database())"""


def unrecorded_locks(connection, backend_pid, relations):
    """The relations a backend holds a lock on that no recorded closure contains, as the committed catalog sees them: what a data
    statement read that the snapshot's closure did not know (a child attached after the snapshot). Indexes, toast tables and the
    system catalogs the engine's own queries touch are not data; a relation this catalog cannot see at all is reported."""
    recorded = {m.oid for relation in relations for m in relation.closure.members}
    found = []
    for oid, kind, namespace in connection.execute(UNRECORDED_LOCKS, [backend_pid]).fetchall():
        if oid in recorded or kind in ("i", "I", "t"):
            continue
        if namespace is not None and (namespace == "information_schema" or namespace.startswith("pg_")):
            continue
        found.append(oid)
    return found


def missing_locks(connection, backend_pid, relations):
    """The members of the recorded closures that can be locked (tables, partitioned tables, views, materialized views) that the
    backend does not hold a lock on, as `pg_locks` lists it: the check that a list of locks that is wrong or empty (another
    pid, another server) cannot make `unrecorded_locks` pass for lack of anything to report."""
    wanted = {m.oid for relation in relations for m in relation.closure.members if m.kind in ("r", "p", "v", "m")}
    held = {row[0] for row in connection.execute(UNRECORDED_LOCKS, [backend_pid]).fetchall()}
    return sorted(wanted - held)


def held_locks(connection):
    """The oids of the relations this backend holds an ACCESS SHARE lock on."""
    return {row[0] for row in connection.execute(HELD_LOCKS).fetchall()}


def unchanged(connection, relations):
    """After the run, from the committed catalog (a statement of its own, outside any transaction): every relation still has
    the name, oid and kind that were read, and its closure, whole, is what was recorded."""
    connection.execute("SET jit = off")     # this session is not the run's: it has not had the engine's settings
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
