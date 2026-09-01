from services.analysis.source_preview import (
    build_source_preview_describe_sql,
    build_source_preview_metadata_sql,
    build_source_preview_spec_from_columns,
    label_source_preview_rows,
    mask_source_preview_rows,
    source_preview_column_labels,
)
from services.chat_workflow import (
    _apply_preview_semantics,
    _preview_distinct_values,
    _validate_preview_semantics,
)


def test_source_preview_selects_bounded_columns_and_injects_tenant():
    spec = build_source_preview_spec_from_columns(
        "orders", ["id", "CustomerId", "amount", "created_at"], "sqlite", "tenant_a", max_columns=2, max_rows=20
    )

    assert spec is not None
    assert spec.selected_columns == ["id", "amount"]
    assert '"CustomerId" = \'tenant_a\'' in spec.sql
    assert "LIMIT 20" in spec.sql


def test_source_preview_refuses_tenant_scoped_source_without_customer_id():
    assert build_source_preview_spec_from_columns("orders", ["id", "CustomerId", "amount"], "sqlite", None) is None


def test_source_preview_is_built_from_database_schema_metadata():
    spec = build_source_preview_spec_from_columns(
        "order_summary", ["store_name", "CustomerId", "first_purchase_members"], "mysql", "tenant_a"
    )

    assert spec is not None
    assert spec.selected_columns == ["store_name", "first_purchase_members"]
    assert "`CustomerId` = 'tenant_a'" in spec.sql
    assert "LIMIT 0" in build_source_preview_metadata_sql("order_summary", "mysql")


def test_source_preview_prioritizes_fields_confirmed_relevant_to_question():
    spec = build_source_preview_spec_from_columns(
        "orders",
        ["id", "CustomerId", "internal_note", "OrderTime", "WarehouseName", "Quantity", "debug_flag"],
        "sqlite",
        "tenant_a",
        question="本月各仓库的出库数量",
        preferred_columns=["WarehouseName", "Quantity", "OrderTime"],
    )

    assert spec is not None
    assert spec.selected_columns == ["WarehouseName", "Quantity", "OrderTime"]
    assert "internal_note" not in spec.sql


def test_source_preview_uses_clickhouse_column_comments_as_display_labels():
    labels = source_preview_column_labels(
        [{"name": "ChannelSource", "comment": "渠道来源"}, {"name": "CreatedTime", "comment": "创建时间"}],
        ["ChannelSource", "CreatedTime"],
    )

    assert build_source_preview_describe_sql("mka_memberses", "clickhouse") == "DESCRIBE TABLE mka_memberses"
    assert label_source_preview_rows([{"ChannelSource": "线上", "CreatedTime": "2026-01-01"}], labels) == [
        {"渠道来源": "线上", "创建时间": "2026-01-01"}
    ]


def test_sensitive_source_preview_values_are_masked():
    rows = [{"姓名": "张三", "email": "alice@example.com", "销售额": 100}]
    masked = mask_source_preview_rows(rows)

    assert masked[0]["姓名"] != "张三"
    assert masked[0]["email"] == "a***@example.com"
    assert masked[0]["销售额"] == 100


def test_preview_semantics_accepts_partial_mapping_and_flexible_business_label():
    rows = [{"CustomerLevel": value} for value in range(13)]
    distinct_values = _preview_distinct_values(rows, ["CustomerLevel"])
    assert len(distinct_values["CustomerLevel"]) == 13

    semantics = _validate_preview_semantics(
        {
            "columns": [{
                "field": "CustomerLevel",
                "display_name": "客户等级",
                "semantic_type": "categorical",
                "value_labels": {"0": "普通", "1": "VIP"},
                "confidence": 0.75,
            }]
        },
        [{"field": "CustomerLevel", "comment": "客户级别说明"}],
        distinct_values,
    )

    assert semantics["CustomerLevel"]["display_name"] == "客户等级"
    assert _apply_preview_semantics(
        [{"CustomerLevel": 0}, {"CustomerLevel": 12}],
        {"CustomerLevel": "CustomerLevel"},
        semantics,
    ) == [{"客户等级": "普通"}, {"客户等级": 12}]
