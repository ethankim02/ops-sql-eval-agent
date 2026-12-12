"""Download the Olist operational dataset, load it into DuckDB and describe its schema.

Source: Olist's own GitHub repository `olist/work-at-olist-data` (datasets/*.csv,
MIT licence). Files are pinned by SHA-256 so a silent upstream change fails loudly
instead of quietly changing every gold answer.
"""

from __future__ import annotations

import hashlib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

BASE_URL = "https://raw.githubusercontent.com/olist/work-at-olist-data/master/datasets/"
# table name -> (file name, sha256)
FILES = {
    "orders": ("olist_orders_dataset.csv", "8df58ef3d2d7e9944010f7beecd9b75367f5588ec6e3c91cec19ae3345ef9ecf"),
    "order_items": ("olist_order_items_dataset.csv", "4f6abdbbc94036d0df4a76fa0520c072e31a40119d70f7f370fba1e2285d2bcb"),
    "order_payments": ("olist_order_payments_dataset.csv", "61674868ed7b872aac3dcd95bf774448a88f6426b183f21be55f75af021ffdec"),
    "order_reviews": ("olist_order_reviews_dataset.csv", "012b61c7593e34f51fa614efdf802b9c7056ce6aae5307ddb93236e7cfc797d7"),
    "customers": ("olist_customers_dataset.csv", "c26c17f59f3027a6a0dbeb8f1fa373c38f3323ecc84f225a8f4820e5bb288df8"),
    "sellers": ("olist_sellers_dataset.csv", "31eb9bd50d684526a78f2389413ce61841e97692de7b828fe7d956b534586312"),
    "products": ("olist_products_dataset.csv", "3e6569628a17fbc75fd206ee357b59e20364b9afa90f5b6cd5b4d624c58aa9cc"),
}
# Zip-code prefixes are identifiers, not numbers: keep leading zeros.
FORCED_TYPES = {
    "customers": {"customer_zip_code_prefix": "VARCHAR"},
    "sellers": {"seller_zip_code_prefix": "VARCHAR"},
}
# Short notes a schema dump cannot infer. They go into the model's context.
COLUMN_NOTES = {
    "orders.order_status": "lifecycle state of the order",
    "orders.order_purchase_timestamp": "when the customer placed the order",
    "orders.order_delivered_customer_date": "actual delivery to the customer; NULL if not delivered",
    "orders.order_estimated_delivery_date": "delivery date promised at purchase",
    "orders.customer_id": "per-order customer key; one person can have several (see customers.customer_unique_id)",
    "order_items.order_item_id": "line number within the order (1, 2, ...); one row per unit sold",
    "order_items.price": "item price in BRL, excluding freight",
    "order_items.freight_value": "freight charged for this item in BRL",
    "order_payments.payment_sequential": "an order paid with several methods has several rows",
    "order_payments.payment_value": "amount paid in BRL by this payment row",
    "order_reviews.review_score": "1 (worst) to 5 (best)",
    "customers.customer_unique_id": "identifies the person across orders",
    "products.product_category_name": "category name in Portuguese; NULL for some products",
    "products.product_name_lenght": "length of the product name (column name is misspelled in the source)",
    "products.product_description_lenght": "length of the description (misspelled in the source)",
}
LOW_CARDINALITY = 30  # list every value of a text column with at most this many


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(raw_dir: Path, verify: bool = True) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    for fname, digest in FILES.values():
        dest = raw_dir / fname
        if not dest.exists():
            print(f"downloading {fname}")
            urllib.request.urlretrieve(BASE_URL + fname, dest)
        if verify and sha256(dest) != digest:
            raise ValueError(f"{fname}: checksum mismatch, upstream file changed")


def build_db(raw_dir: Path, db_path: Path) -> None:
    """Load every CSV in raw_dir into a fresh DuckDB file."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    try:
        for table, (fname, _) in FILES.items():
            path = (raw_dir / fname).as_posix()
            types = FORCED_TYPES.get(table)
            opt = f", types={types!r}" if types else ""
            con.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv('{path}', header=true{opt})")
    finally:
        con.close()


@dataclass
class Column:
    name: str
    type: str
    nulls: int
    values: list[str] | None = None  # every distinct value, for low-cardinality text
    note: str | None = None


@dataclass
class Table:
    name: str
    rows: int
    columns: list[Column] = field(default_factory=list)


@dataclass
class Schema:
    tables: list[Table]
    joins: list[tuple[str, str, str, str]]  # (child table, column, parent table, column)

    def render(self) -> str:
        """Schema text for the model: tables, types, nulls, enumerations, join keys."""
        out = []
        for t in self.tables:
            out.append(f"TABLE {t.name}  -- {t.rows:,} rows")
            for c in t.columns:
                extra = []
                if c.note:
                    extra.append(c.note)
                if c.nulls:
                    extra.append(f"{c.nulls:,} NULLs")
                if c.values is not None:
                    extra.append("values: " + ", ".join(repr(v) for v in c.values))
                tail = f"  -- {'; '.join(extra)}" if extra else ""
                out.append(f"  {c.name} {c.type}{tail}")
            out.append("")
        out.append("JOIN KEYS (verified by value containment)")
        for child, col, parent, pcol in self.joins:
            out.append(f"  {child}.{col} -> {parent}.{pcol}")
        return "\n".join(out)


def infer_schema(con: duckdb.DuckDBPyConnection) -> Schema:
    tables = []
    names = [
        r[0]
        for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main' ORDER BY table_name").fetchall()
    ]
    for name in names:
        rows = con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
        t = Table(name, rows)
        for col, typ in con.execute(
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_name=? ORDER BY ordinal_position", [name]
        ).fetchall():
            nulls, distinct = con.execute(f'SELECT count(*) - count("{col}"), approx_count_distinct("{col}") FROM "{name}"').fetchone()
            values = None
            if typ == "VARCHAR" and distinct <= LOW_CARDINALITY:
                values = [
                    r[0] for r in con.execute(f'SELECT DISTINCT "{col}" FROM "{name}" WHERE "{col}" IS NOT NULL ORDER BY 1').fetchall()
                ]
                if len(values) > LOW_CARDINALITY:
                    values = None
            t.columns.append(Column(col, typ, nulls, values, COLUMN_NOTES.get(f"{name}.{col}")))
        tables.append(t)
    return Schema(tables, infer_joins(con, tables))


def infer_joins(con, tables: list[Table]) -> list[tuple[str, str, str, str]]:
    """Find foreign keys: an *_id column whose values all appear in a table where it is unique."""
    by_col: dict[str, list[str]] = {}
    for t in tables:
        for c in t.columns:
            if c.name.endswith("_id"):
                by_col.setdefault(c.name, []).append(t.name)
    joins = []
    for col, owners in sorted(by_col.items()):
        parents = [t for t in owners if con.execute(f'SELECT count(*) = count(DISTINCT "{col}") FROM "{t}"').fetchone()[0]]
        for parent in parents:
            for child in owners:
                if child == parent:
                    continue
                orphans = con.execute(
                    f'SELECT count(*) FROM "{child}" c WHERE c."{col}" IS NOT NULL AND NOT EXISTS '
                    f'(SELECT 1 FROM "{parent}" p WHERE p."{col}" = c."{col}")'
                ).fetchone()[0]
                if orphans == 0 and (parent, col, child, col) not in joins:
                    joins.append((child, col, parent, col))
    return joins
