"""Error taxonomy for generated SQL.

Failures that stop a query from running are labelled from the validator or the
database error. Queries that run but return the wrong answer are diagnosed by
diffing their structure against the gold query: which base tables, join keys,
aggregates, filters and ordering each one uses. That diagnosis is a heuristic;
`mutations.py` measures how often it names the error that was actually planted.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from sqlglot import exp

# Ordered: the first differing aspect becomes the primary label.
EXECUTION_LABELS = ("refusal", "no_sql", "parse_error", "unsafe_sql", "unknown_identifier", "runtime_error", "timeout", "too_many_rows")
MISMATCH_LABELS = (
    "wrong_tables",
    "wrong_join",
    "wrong_aggregation",
    "wrong_filter",
    "wrong_ordering_limit",
    "wrong_columns",
    "other_mismatch",
)
ALL_LABELS = EXECUTION_LABELS + MISMATCH_LABELS

DESCRIPTIONS = {
    "refusal": "model declined to answer",
    "no_sql": "response held no query",
    "parse_error": "not valid DuckDB SQL",
    "unsafe_sql": "not a single read-only SELECT",
    "unknown_identifier": "table or column that does not exist (schema linking)",
    "runtime_error": "query failed at run time (types, casts, functions)",
    "timeout": "ran past the time limit",
    "too_many_rows": "returned more than the row cap",
    "wrong_tables": "different set of base tables than gold",
    "wrong_join": "same tables, different join keys",
    "wrong_aggregation": "different aggregate functions or grouping",
    "wrong_filter": "different WHERE/HAVING conditions",
    "wrong_ordering_limit": "different ORDER BY or LIMIT",
    "wrong_columns": "right number of rows, wrong values in the selected columns",
    "other_mismatch": "wrong answer, no structural difference found",
}


def _strip(node: exp.Expression) -> str:
    """SQL text with table qualifiers and aliases removed, lowercased."""

    def drop(n):
        if isinstance(n, exp.Column) and n.table:
            return exp.column(n.name)
        return n

    return node.copy().transform(drop).sql(dialect="duckdb").lower()


def _conjuncts(cond: exp.Expression):
    if isinstance(cond, exp.And):
        yield from _conjuncts(cond.left)
        yield from _conjuncts(cond.right)
    elif isinstance(cond, exp.Paren):
        yield from _conjuncts(cond.this)
    else:
        yield cond


def _is_column_equality(c: exp.Expression) -> bool:
    return isinstance(c, exp.EQ) and isinstance(c.left, exp.Column) and isinstance(c.right, exp.Column)


@dataclass
class Features:
    tables: frozenset
    joins: frozenset
    aggregates: Counter
    group_by: frozenset
    filters: frozenset
    ordering: tuple
    limit: str | None


def features(tree: exp.Expression) -> Features:
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables = frozenset(t.name.lower() for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in cte_names)
    joins, filters = set(), set()
    for j in tree.find_all(exp.Join):
        on = j.args.get("on")
        if on is not None:
            for c in _conjuncts(on):
                if _is_column_equality(c):
                    joins.add(frozenset((c.left.name.lower(), c.right.name.lower())))
                else:
                    filters.add(_strip(c))
        for col in j.args.get("using") or []:
            joins.add(frozenset((col.name.lower(),)))
    for clause in list(tree.find_all(exp.Where)) + list(tree.find_all(exp.Having)):
        for c in _conjuncts(clause.this):
            if _is_column_equality(c) and c.left.table != c.right.table:
                joins.add(frozenset((c.left.name.lower(), c.right.name.lower())))
            else:
                filters.add(_strip(c))
    aggregates = Counter()
    for a in tree.find_all(exp.AggFunc):
        distinct = a.find(exp.Distinct) is not None
        cols = tuple(sorted({c.name.lower() for c in a.find_all(exp.Column)}))
        aggregates[(a.key, distinct, cols)] += 1
    group_by = frozenset(_strip(g) for grp in tree.find_all(exp.Group) for g in grp.expressions)
    ordering = tuple((_strip(o.this), bool(o.args.get("desc"))) for ord_ in tree.find_all(exp.Order) for o in ord_.expressions)
    lim = tree.args.get("limit")
    limit = _strip(lim.expression) if lim is not None and lim.expression is not None else None
    return Features(tables, frozenset(joins), aggregates, group_by, frozenset(filters), ordering, limit)


def diagnose_mismatch(gold: exp.Expression, gen: exp.Expression, same_row_count: bool) -> list[str]:
    """All mismatch labels that apply, most fundamental first."""
    fg, fp = features(gold), features(gen)
    labels = []
    if fg.tables != fp.tables:
        labels.append("wrong_tables")
    elif fg.joins != fp.joins:
        labels.append("wrong_join")
    if fg.aggregates != fp.aggregates or fg.group_by != fp.group_by:
        labels.append("wrong_aggregation")
    if fg.filters != fp.filters:
        labels.append("wrong_filter")
    if fg.ordering != fp.ordering or fg.limit != fp.limit:
        labels.append("wrong_ordering_limit")
    if not labels:
        labels.append("wrong_columns" if same_row_count else "other_mismatch")
    return labels
