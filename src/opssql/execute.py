"""Run a query against the reference DuckDB file, read-only, with a time limit."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

MAX_ROWS = 100_000


@dataclass
class Result:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    error: str | None = None
    error_kind: str | None = None  # unknown_identifier | parse_error | runtime_error | timeout | too_many_rows
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None


def connect(db_path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(db_path), read_only=True, config={"enable_external_access": False, "threads": 2})


def classify_db_error(e: Exception) -> str:
    if isinstance(e, (duckdb.BinderException, duckdb.CatalogException)):
        return "unknown_identifier"
    if isinstance(e, duckdb.ParserException):  # sqlglot accepted it, DuckDB did not
        return "parse_error"
    if isinstance(e, duckdb.InterruptException):
        return "timeout"
    return "runtime_error"


def run(con: duckdb.DuckDBPyConnection, sql: str, timeout_s: float = 20.0) -> Result:
    timer = threading.Timer(timeout_s, con.interrupt)
    t0 = time.perf_counter()
    timer.start()
    try:
        cur = con.execute(sql)
        columns = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(MAX_ROWS + 1)
    except duckdb.Error as e:
        kind = classify_db_error(e)
        msg = str(e).strip().splitlines()[0]
        return Result(error=msg, error_kind=kind, seconds=time.perf_counter() - t0)
    finally:
        timer.cancel()
    seconds = time.perf_counter() - t0
    if len(rows) > MAX_ROWS:
        return Result(columns, [], f"more than {MAX_ROWS:,} rows", "too_many_rows", seconds)
    return Result(columns, rows, seconds=seconds)
