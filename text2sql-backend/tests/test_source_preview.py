from services.analysis.source_preview import build_source_preview_spec, mask_source_preview_rows


def test_source_preview_selects_bounded_columns_and_injects_tenant():
    ddl = "CREATE TABLE orders (id INT, CustomerId TEXT, amount REAL, created_at TEXT);"

    spec = build_source_preview_spec(ddl, "orders", "sqlite", "tenant_a", max_columns=2, max_rows=20)

    assert spec is not None
    assert spec.selected_columns == ["id", "amount"]
    assert '"CustomerId" = \'tenant_a\'' in spec.sql
    assert "LIMIT 20" in spec.sql


def test_source_preview_refuses_table_not_present_in_ddl():
    assert build_source_preview_spec("CREATE TABLE orders (id INT);", "users", "sqlite", None) is None


def test_source_preview_supports_view_projection_and_injects_tenant():
    ddl = "CREATE VIEW order_summary AS SELECT id, CustomerId, amount AS total FROM orders;"

    spec = build_source_preview_spec(ddl, "order_summary", "mysql", "tenant_a", max_rows=20)

    assert spec is not None
    assert spec.selected_columns == ["id", "total"]
    assert "FROM order_summary" in spec.sql
    assert "`CustomerId` = 'tenant_a'" in spec.sql
    assert "LIMIT 20" in spec.sql


def test_source_preview_supports_explicit_view_column_list():
    ddl = "CREATE VIEW order_summary (id, CustomerId, total) AS SELECT a, b, c FROM orders;"

    spec = build_source_preview_spec(ddl, "order_summary", "mysql", "tenant_a")

    assert spec is not None
    assert spec.selected_columns == ["id", "total"]


def test_source_preview_refuses_view_with_unknown_star_schema():
    ddl = "CREATE VIEW order_summary AS SELECT orders.* FROM orders;"

    assert build_source_preview_spec(ddl, "order_summary", "mysql", "tenant_a") is None


def test_sensitive_source_preview_values_are_masked():
    rows = [{"姓名": "张三", "email": "alice@example.com", "销售额": 100}]
    masked = mask_source_preview_rows(rows)

    assert masked[0]["姓名"] != "张三"
    assert masked[0]["email"] == "a***@example.com"
    assert masked[0]["销售额"] == 100
