from services.analysis.adaptive_loop import (
    build_full_count_query,
    execute_derived_followup,
    plan_followup,
)


def test_truncated_result_plans_one_full_count_query():
    decision = plan_followup("列出订单", [{"id": 1}], [], {
        "quality_flags": [{"code": "truncated"}], "fields": [],
    }, has_replayable_query=True)
    sql = build_full_count_query("SELECT id FROM orders ORDER BY id LIMIT 500", "sqlite")

    assert decision["action"] == "count_full_result"
    assert decision["max_steps"] == 1
    assert "COUNT(*)" in sql
    assert "LIMIT" not in sql
    assert "ORDER BY" not in sql


def test_high_null_result_derives_quality_artifact():
    profile = {"quality_flags": [{"code": "high_null_ratio"}], "fields": [
        {"field_id": "地区", "label": "地区", "null_ratio": 0.6, "distinct_count": 2},
    ]}
    decision = plan_followup("检查数据", [{"地区": None}], [], profile, has_replayable_query=False)
    rows = execute_derived_followup(decision, [{"地区": None}], profile)

    assert decision["action"] == "derive_data_quality"
    assert rows == [{"字段": "地区", "空值比例": 0.6, "非空去重值数": 2}]


def test_numeric_result_derives_bounded_summary():
    profile = {"quality_flags": [], "fields": [
        {"field_id": "销售额", "label": "销售额", "numeric": {"min": 1, "max": 9, "avg": 5}},
    ]}
    decision = plan_followup("分析销售", [{"销售额": 1}] * 3, [], profile, has_replayable_query=False)
    rows = execute_derived_followup(decision, [{"销售额": 1}] * 3, profile)

    assert decision["action"] == "derive_numeric_summary"
    assert rows[0]["平均值"] == 5
