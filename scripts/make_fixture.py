"""Cut a small, referentially complete sample of Olist for the test suite.

Keeps orders whose order_id starts with '00'-'03' (about 1.5% of orders) and every
row in other tables that those orders reference.
"""

import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "olist.duckdb"
OUT = ROOT / "tests" / "fixtures" / "olist_sample"

sys.path.insert(0, str(ROOT / "src"))
from opssql.loader import FILES  # noqa: E402

con = duckdb.connect(str(DB), read_only=True)
con.execute("CREATE TEMP TABLE keep AS SELECT order_id, customer_id FROM orders WHERE order_id < '04'")
queries = {
    "orders": "SELECT o.* FROM orders o JOIN keep USING (order_id)",
    "order_items": "SELECT i.* FROM order_items i JOIN keep USING (order_id)",
    "order_payments": "SELECT p.* FROM order_payments p JOIN keep USING (order_id)",
    "order_reviews": "SELECT r.* FROM order_reviews r JOIN keep USING (order_id)",
    "customers": "SELECT c.* FROM customers c JOIN keep USING (customer_id)",
    "sellers": "SELECT * FROM sellers WHERE seller_id IN (SELECT seller_id FROM order_items JOIN keep USING (order_id))",
    "products": "SELECT * FROM products WHERE product_id IN (SELECT product_id FROM order_items JOIN keep USING (order_id))",
}
OUT.mkdir(parents=True, exist_ok=True)
for table, q in queries.items():
    dest = (OUT / FILES[table][0]).as_posix()
    con.execute(f"COPY ({q} ORDER BY ALL) TO '{dest}' (HEADER, DELIMITER ',')")
    print(table, con.execute(f"SELECT count(*) FROM ({q})").fetchone()[0])
