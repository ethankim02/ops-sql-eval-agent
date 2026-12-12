"""Static checks on generated SQL before it reaches the database.

Only a single read-only query is allowed. The DuckDB connection is also opened
read-only with external access off (see execute.py), so this is the first of
two layers, not the only one.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp

DIALECT = "duckdb"
QUERY_ROOTS = (exp.Select, exp.Union, exp.Except, exp.Intersect)
FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Pragma,
    exp.Set,
    exp.Use,
    exp.Attach,
    exp.Detach,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.LoadData,
)
# Table functions that read files or the network, and functions with side effects.
FORBIDDEN_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_ndjson",
    "read_text",
    "read_blob",
    "parquet_scan",
    "glob",
    "sniff_csv",
    "query_table",
    "query",
    "getenv",
    "install",
    "load",
}


class ValidationError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # "parse_error" | "unsafe_sql"


def _function_names(tree: exp.Expression):
    for node in tree.find_all(exp.Func):
        if isinstance(node, exp.Anonymous):
            yield str(node.this).lower()
        else:
            yield node.sql_name().lower()
            for name in getattr(node, "_sql_names", []) or []:
                yield name.lower()


def validate(sql: str) -> exp.Expression:
    """Return the parsed query, or raise ValidationError."""
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        raise ValidationError("parse_error", "empty query")
    try:
        statements = [s for s in sqlglot.parse(text, read=DIALECT) if s is not None]
    except sqlglot.errors.ParseError as e:
        raise ValidationError("parse_error", str(e).splitlines()[0]) from e
    if len(statements) != 1:
        raise ValidationError("unsafe_sql", f"expected one statement, got {len(statements)}")
    tree = statements[0]
    if not isinstance(tree, QUERY_ROOTS):
        raise ValidationError("unsafe_sql", f"only SELECT queries are allowed, got {tree.key.upper()}")
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise ValidationError("unsafe_sql", f"forbidden statement: {node.key.upper()}")
    bad = sorted(set(_function_names(tree)) & FORBIDDEN_FUNCTIONS)
    if bad:
        raise ValidationError("unsafe_sql", f"forbidden function: {', '.join(bad)}")
    for table in tree.find_all(exp.Table):
        if isinstance(table.this, exp.Literal) or "." in table.name or "/" in table.name:
            raise ValidationError("unsafe_sql", f"file or qualified table reference: {table.sql()}")
    return tree
