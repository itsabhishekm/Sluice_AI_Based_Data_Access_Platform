"""Parse with sqlglot and allow one read-only SELECT over granted tables and allowed columns only.

Rules (Part 4): single SELECT; every table must be granted; every column must be in the allowed set for its table;
no SELECT * (it would silently widen with the schema); only allowlisted functions; a LIMIT is always applied.
"""
from dataclasses import dataclass

import sqlglot
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sqlglot import exp

log = get_logger("sql")

SAFE_FUNCTIONS = {"count", "sum", "avg", "min", "max", "round", "coalesce", "lower", "upper", "length",
                  "date_trunc", "extract", "abs", "cast"}


@dataclass(frozen=True)
class Allowed:
    """table name -> set of column names the caller may read."""
    tables: dict[str, frozenset[str]]


@dataclass(frozen=True)
class FilterResult:
    sql: str
    tables: list[str]
    columns: list[str]
    limit: int
    aggregate: bool = False                 # the query summarises rows (aggregate function or GROUP BY)
    joins: bool = False
    predicates: tuple[str, ...] = ()        # WHERE conjuncts, so activity can be compared between users


def _block(code: str, msg: str, **detail) -> SluiceError:
    log.decision("SQL filter BLOCKED a statement", code=code, why=msg)
    return SluiceError("blocked_by_guardrail", msg, {"code": code, **detail})


def _conjuncts(node):
    if isinstance(node, exp.And):
        yield from _conjuncts(node.left)
        yield from _conjuncts(node.right)
    else:
        yield node


def check_sql(sql: str, allowed: Allowed, max_rows: int) -> FilterResult:
    if max_rows <= 0:
        raise ValueError("max_rows must be positive")
    try:
        stmts = sqlglot.parse(sql, read="postgres")
    except sqlglot.errors.ParseError as e:
        raise _block("not_select", "the SQL could not be parsed") from e
    stmts = [s for s in stmts if s is not None]
    if len(stmts) != 1 or not isinstance(stmts[0], exp.Select):
        raise _block("not_select", "only a single SELECT statement is allowed")
    tree = stmts[0]
    if any(tree.find(k) for k in (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Command, exp.Into)):
        raise _block("not_select", "the statement changes data or schema")

    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    tables = [t for t in tree.find_all(exp.Table) if t.name not in ctes]
    for t in tables:
        if t.name not in allowed.tables:
            raise _block("table_not_granted", f"no grant for table {t.name!r}", table=t.name)

    if tree.find(exp.Star) and not all(isinstance(s.parent, exp.Count) for s in tree.find_all(exp.Star)):
        raise _block("column_not_allowed", "SELECT * is not allowed; name the columns", column="*")

    for f in tree.find_all(exp.Func):
        name = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()     # an unknown function is an Anonymous node: report its real name
        if isinstance(f, (exp.Column, exp.Cast)) or name in SAFE_FUNCTIONS or isinstance(f, (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max)):
            continue
        # sqlglot models operators and CASE as function nodes; they are syntax, not callable functions
        if isinstance(f, (exp.Binary, exp.Unary, exp.Between, exp.In, exp.Case, exp.If)):
            continue
        if isinstance(f, (exp.Anonymous, exp.Func)) and name not in SAFE_FUNCTIONS:
            raise _block("unsafe_function", f"function {name!r} is not allowed; the only functions allowed are {sorted(SAFE_FUNCTIONS)}", function=name)

    alias_to_table = {(t.alias or t.name): t.name for t in tables}
    union = set().union(*(allowed.tables[t.name] for t in tables)) if tables else set()
    used = []
    select_aliases = {a.alias for a in tree.find_all(exp.Alias)}
    for c in tree.find_all(exp.Column):
        if not c.table and c.name in select_aliases:
            continue
        if c.table:
            tname = alias_to_table.get(c.table)
            if tname is None or c.name not in allowed.tables[tname]:
                raise _block("column_not_allowed", f"column {c.sql()!r} is not allowed", column=c.name)
        elif c.name not in union:
            raise _block("column_not_allowed", f"column {c.name!r} is not allowed", column=c.name)
        used.append(c.name)

    existing = tree.args.get("limit")
    limit = max_rows
    if existing is not None and isinstance(existing.expression, exp.Literal) and existing.expression.is_int:
        limit = min(int(existing.expression.name), max_rows)
    tree.set("limit", exp.Limit(expression=exp.Literal.number(limit)))
    where = tree.args.get("where")
    return FilterResult(sql=tree.sql(dialect="postgres"), tables=sorted({t.name for t in tables}),
                        columns=sorted(set(used)), limit=limit,
                        aggregate=bool(tree.find(exp.AggFunc) or tree.args.get("group")), joins=bool(tree.find(exp.Join)),
                        predicates=tuple(sorted(p.sql(dialect="postgres") for p in _conjuncts(where.this))) if where else ())


def selects_literal_text(sql: str) -> bool:
    """True when a SELECT list contains a bare text value as a column (SELECT ref_id, 'some made-up reason' AS reason). A text value in WHERE, as in
    user_name = 'Hannah Becker', is a normal filter and is not flagged. A statement that cannot be parsed returns False: check_sql rejects it."""
    try:
        stmts = sqlglot.parse(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return False
    for s in stmts:
        for sel in (s.find_all(exp.Select) if s is not None else []):
            for e in sel.expressions:
                inner = e.this if isinstance(e, exp.Alias) else e
                while isinstance(inner, exp.Cast):
                    inner = inner.this
                if isinstance(inner, exp.Literal) and inner.is_string:
                    return True
    return False
