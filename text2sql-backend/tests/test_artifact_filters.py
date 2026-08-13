import pytest

from services.analysis.filter_service import (
    InvalidArtifactFilter,
    apply_view_filters,
    build_filter_schema,
    build_filtered_query,
    filterable_schema,
)


SCHEMA = [
    {"field_id": "区域", "label": "区域", "logical_type": "text"},
    {"field_id": "销售额", "label": "销售额", "logical_type": "number"},
]


def test_view_filter_and_schema():
    rows = [{"区域": "华东", "销售额": 10}, {"区域": "华南", "销售额": 20}]
    filters = [{"field_id": "区域", "operator": "eq", "value": "华东"}]

    assert apply_view_filters(rows, filters, SCHEMA) == [rows[0]]
    assert "contains" in build_filter_schema(SCHEMA)["fields"][0]["operators"]
    assert "gt" in build_filter_schema(SCHEMA)["fields"][1]["operators"]


def test_rerun_filter_wraps_original_query_and_removes_old_limit():
    sql = 'SELECT region AS "区域", SUM(amount) AS "销售额" FROM orders GROUP BY region LIMIT 500'
    filters = [{"field_id": "销售额", "operator": "gte", "value": 100}]

    filtered = build_filtered_query(sql, filters, SCHEMA, "sqlite", 100)

    assert "_base" in filtered
    assert '"_base"."销售额" >= 100' in filtered
    assert "LIMIT 100" in filtered
    assert filtered.count("LIMIT") == 1


def test_unknown_field_is_rejected():
    with pytest.raises(InvalidArtifactFilter):
        apply_view_filters([], [{"field_id": "secret", "operator": "eq", "value": 1}], SCHEMA)


def test_contains_rerun_escapes_sql_wildcards():
    schema = [{"field_id": "名称", "label": "名称", "logical_type": "text"}]
    sql = build_filtered_query(
        'SELECT name AS "名称" FROM products',
        [{"field_id": "名称", "operator": "contains", "value": "100%_A"}],
        schema, "sqlite", 100,
    )

    assert "LIKE '%100\\%\\_A%' ESCAPE '\\'" in sql


def test_missing_or_invalid_numeric_value_is_rejected():
    with pytest.raises(InvalidArtifactFilter):
        apply_view_filters([], [{"field_id": "销售额", "operator": "gte", "value": None}], SCHEMA)
    with pytest.raises(InvalidArtifactFilter):
        apply_view_filters([], [{"field_id": "销售额", "operator": "gte", "value": "很多"}], SCHEMA)


def test_date_range_operator_and_sensitive_field_visibility():
    schema = [
        {"field_id": "日期", "logical_type": "date"},
        {"field_id": "手机号", "logical_type": "text"},
    ]

    public_schema = build_filter_schema(schema)

    assert "between" in public_schema["fields"][0]["operators"]
    assert [item["field_id"] for item in filterable_schema(schema)] == ["日期"]
    assert len(filterable_schema(schema, allow_sensitive=True)) == 2

    with pytest.raises(InvalidArtifactFilter):
        apply_view_filters(
            [],
            [{"field_id": "日期", "operator": "between", "value": ["2020-01-01", "2026-01-01"]}],
            schema,
            max_date_range_days=365,
        )
