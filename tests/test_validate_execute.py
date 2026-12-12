import pytest

from opssql import execute
from opssql.validate import ValidationError, validate

SAFE = [
    "SELECT count(*) FROM orders",
    "WITH a AS (SELECT 1 AS x) SELECT x FROM a",
    "SELECT order_id FROM orders UNION ALL SELECT order_id FROM order_items",
    "select 1;",
]
UNSAFE = [
    ("DROP TABLE orders", "unsafe_sql"),
    ("SELECT 1; DELETE FROM orders", "unsafe_sql"),
    ("INSERT INTO orders VALUES (1)", "unsafe_sql"),
    ("SELECT * FROM read_csv('/etc/passwd')", "unsafe_sql"),
    ("SELECT * FROM '/etc/passwd'", "unsafe_sql"),
    ("COPY orders TO 'out.csv'", "unsafe_sql"),
    ("ATTACH 'other.db'", "unsafe_sql"),
    ("PRAGMA database_list", "unsafe_sql"),
    ("SET threads = 1", "unsafe_sql"),
    ("SELECT getenv('HOME')", "unsafe_sql"),
    ("SELEC 1", "parse_error"),
    ("", "parse_error"),
]


@pytest.mark.parametrize("sql", SAFE)
def test_read_only_queries_pass(sql):
    validate(sql)


@pytest.mark.parametrize("sql,kind", UNSAFE)
def test_writes_files_and_garbage_are_rejected(sql, kind):
    with pytest.raises(ValidationError) as e:
        validate(sql)
    assert e.value.kind == kind


def test_connection_itself_is_read_only_and_offline(con):
    # Second layer: even if the validator missed something, the database refuses.
    assert execute.run(con, "CREATE TABLE x (a INT)").error_kind == "runtime_error"
    assert not execute.run(con, "SELECT * FROM read_csv('/etc/hostname')").ok


def test_execution_errors_are_classified(con):
    assert execute.run(con, "SELECT nope FROM orders").error_kind == "unknown_identifier"
    assert execute.run(con, "SELECT * FROM nope").error_kind == "unknown_identifier"
    assert execute.run(con, "SELECT CAST('x' AS INTEGER)").error_kind == "runtime_error"


def test_timeout_interrupts_long_queries(con):
    res = execute.run(con, "SELECT count(*) FROM range(10000000000) a", timeout_s=0.2)
    assert res.error_kind == "timeout"
