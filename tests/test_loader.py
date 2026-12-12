from opssql import loader


def test_schema_lists_tables_enums_and_verified_joins(con):
    s = loader.infer_schema(con)
    names = {t.name for t in s.tables}
    assert names == set(loader.FILES)
    orders = next(t for t in s.tables if t.name == "orders")
    status = next(c for c in orders.columns if c.name == "order_status")
    assert "delivered" in status.values
    assert ("order_items", "order_id", "orders", "order_id") in s.joins
    assert ("order_items", "seller_id", "sellers", "seller_id") in s.joins
    text = s.render()
    assert "TABLE order_items" in text and "JOIN KEYS" in text


def test_zip_codes_keep_leading_zeros(con):
    types = dict(con.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'customers'").fetchall())
    assert types["customer_zip_code_prefix"] == "VARCHAR"


def test_checksums_are_pinned_for_every_table():
    assert all(len(d) == 64 for _, d in loader.FILES.values())
