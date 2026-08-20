"""Tests for follow-up "analyze this result" processing helpers."""

from services.analysis.result_processing import (
    build_count_sql,
    build_previous_result_prompt,
    build_processing_sql,
    build_sample_sql,
    compute_operation_over_rows,
    deterministic_message,
    profile_to_rows,
    sanitize_operation,
)
from services.analysis.artifact_profiler import profile_artifact_rows

UNBOUNDED = (
    "SELECT Id AS 会员ID, Name AS 会员姓名, Amount AS 金额, Region AS 地区 "
    "FROM mka_memberses WHERE CustomerId = 1"
)

ROWS = [
    {"会员ID": 1, "会员姓名": "张三", "金额": 100.0, "地区": "华东"},
    {"会员ID": 2, "会员姓名": "李四", "金额": 200.0, "地区": "华南"},
    {"会员ID": 3, "会员姓名": "王五", "金额": 50.0, "地区": "华东"},
]


def test_sanitize_operation_resolves_columns():
    op = sanitize_operation({"type": "sum", "field": "金额"}, ROWS)
    assert op["type"] == "sum"
    assert op["field"] == "金额"


def test_sanitize_operation_falls_back_on_unknown_field():
    op = sanitize_operation({"type": "sum", "field": "不存在的列"}, ROWS)
    assert op["type"] == "open_analysis"


def test_sanitize_operation_ambiguous_field_falls_back():
    rows = [{"金额": 100.0, "金额占比": 0.1}]
    # 精确匹配优先
    assert sanitize_operation({"type": "sum", "field": "金额"}, rows)["field"] == "金额"
    # 单个字符命中多列属于歧义，宁可回落 open_analysis 也不猜列
    assert sanitize_operation({"type": "sum", "field": "额"}, rows)["type"] == "open_analysis"


def test_sanitize_operation_resolves_group_by():
    op = sanitize_operation({"type": "distribution", "group_by": "地区"}, ROWS)
    assert op["type"] == "distribution"
    assert op["group_by"] == "地区"


def test_processing_sql_builds_valid_rewrites():
    for dialect in ("mysql", "clickhouse"):
        for op_type, op in (
            ("sum", {"type": "sum", "field": "金额"}),
            ("avg", {"type": "avg", "field": "金额"}),
            ("count", {"type": "count"}),
            ("top", {"type": "top", "field": "金额", "k": 5}),
            ("distribution", {"type": "distribution", "group_by": "地区"}),
        ):
            sql = build_processing_sql(UNBOUNDED, op, dialect)
            assert "SELECT" in sql.upper()
            assert "_previous_result" in sql
    # ORDER BY must reference the alias, not a raw COUNT(*) AS expression.
    dist_sql = build_processing_sql(UNBOUNDED, {"type": "distribution", "group_by": "地区"}, "mysql")
    assert "ORDER BY `记录数` DESC" in dist_sql
    assert "COUNT(*) AS" not in dist_sql.split("ORDER BY")[1]


def test_count_and_sample_wrappers():
    assert "COUNT(*)" in build_count_sql(UNBOUNDED, "mysql")
    sample = build_sample_sql(UNBOUNDED, "mysql", limit=50)
    assert "LIMIT 50" in sample


def test_compute_operation_over_rows():
    assert compute_operation_over_rows({"type": "sum", "field": "金额"}, ROWS) == [{"合计": 350.0}]
    assert compute_operation_over_rows({"type": "count"}, ROWS) == [{"记录数": 3}]
    dist = compute_operation_over_rows({"type": "distribution", "group_by": "地区"}, ROWS)
    assert dist[0] == {"分类": "华东", "记录数": 2}
    top = compute_operation_over_rows({"type": "top", "field": "金额", "k": 1}, ROWS)
    assert top[0]["会员ID"] == 2


def test_deterministic_message():
    message, chart = deterministic_message({"type": "sum", "field": "金额"}, [{"合计": 350.0}])
    assert "350" in message
    assert chart == "table"
    message, chart = deterministic_message({"type": "distribution", "group_by": "地区"}, [{"地区": "华东", "记录数": 2}])
    assert chart == "pie"


def test_previous_result_prompt_discloses_sampling():
    schema = [{"field_id": "金额", "label": "金额", "logical_type": "number"}]
    profile = profile_artifact_rows(ROWS, schema, False)
    sampled_prompt = build_previous_result_prompt("分析一下", ROWS[:1], 1000, True, profile)
    assert "基于采样而非全量" in sampled_prompt
    full_prompt = build_previous_result_prompt("分析一下", ROWS, 3, False, profile)
    assert "已覆盖全部结果" in full_prompt


def test_profile_to_rows_compact():
    schema = [{"field_id": "金额", "label": "金额", "logical_type": "number"}]
    profile = profile_artifact_rows(ROWS, schema, False)
    rows = profile_to_rows(profile)
    assert rows and rows[0]["字段"] == "金额"
    assert rows[0]["平均值"] is not None
