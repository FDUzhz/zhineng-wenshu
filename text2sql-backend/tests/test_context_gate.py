"""Tests for conversation-context helper functions."""

from unittest.mock import MagicMock

from services.context_gate import (
    build_resolver_context,
    classify_result_answerable,
    compact_history_for_context_gate,
    get_latest_successful_sql_context,
    resolve_conversational_query,
)


def test_compact_history_limits_recent_turns():
    history = [
        {"role": "user", "content": "第一轮问题"},
        {"role": "system", "content": "第一轮回答"},
        {"role": "user", "content": "第二轮问题"},
        {"role": "system", "sql": "SELECT * FROM second_table"},
        {"role": "user", "content": "第三轮问题"},
    ]

    text = compact_history_for_context_gate(history, max_turns=1)

    assert "第一轮" not in text
    assert "第三轮问题" in text


def test_compact_history_prefers_structured_query_and_business_summary():
    text = compact_history_for_context_gate([
        {"role": "user", "content": "统计去年各城市支付金额"},
        {
            "role": "system",
            "standalone_question": "统计 2025 年各城市支付金额",
            "query_summary": "已按城市汇总支付金额并排序",
            "sql": "SELECT should_not_be_in_context",
        },
    ])

    assert "独立化问题: 统计 2025 年各城市支付金额" in text
    assert "已执行查询的业务摘要: 已按城市汇总支付金额并排序" in text
    assert "SELECT should_not_be_in_context" not in text
    assert "已生成SQL: 是" in text


def test_compact_history_only_includes_raw_sql_when_requested():
    history = [
        {"role": "user", "content": "统计扫码量"},
        {"role": "system", "sql": "SELECT COUNT(*) FROM scans"},
    ]

    compact = compact_history_for_context_gate(history, include_sql=False)
    repair_context = compact_history_for_context_gate(history, include_sql=True)

    assert "SELECT COUNT(*) FROM scans" not in compact
    assert "SELECT COUNT(*) FROM scans" in repair_context


def test_get_latest_successful_sql_context_skips_failed_sql_turn():
    context = get_latest_successful_sql_context([
        {"id": "u1", "role": "user", "content": "第一问"},
        {"id": "a1", "role": "system", "sql": "SELECT 1"},
        {"id": "u2", "role": "user", "content": "第二问"},
        {"id": "a2", "role": "system", "sql": "SELECT broken", "error": "execution failed"},
    ])

    assert context == {"question": "第一问", "sql": "SELECT 1", "message_id": "a1"}


def test_resolver_returns_auditable_follow_up_plan():
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content='''
        {"action":"follow_up","standalone_question":"统计 2026 年上海市支付金额", "inherited":["指标：支付金额"], "overridden":["时间：2026年", "地区：上海"], "clarification":""}
    '''))]
    client = MagicMock()
    client.chat.completions.create.return_value = response

    result = resolve_conversational_query(
        client, "test-model", "今年上海的呢？", "用户: 统计去年支付金额"
    )

    assert result["action"] == "follow_up"
    assert result["standalone_question"] == "统计 2026 年上海市支付金额"
    assert result["inherited"] == ["指标：支付金额"]


def test_resolver_treats_previous_sql_correction_as_follow_up():
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content='''
        {"action":"follow_up","standalone_question":"统计近半年用户扫码量", "inherited":["时间：近半年"], "overridden":["统计口径：扫码次数"], "clarification":""}
    '''))]
    client = MagicMock()
    client.chat.completions.create.return_value = response

    result = resolve_conversational_query(
        client,
        "test-model",
        "上一条 SQL 不应该对用户去重",
        "用户: 统计近半年用户扫码量\n已生成SQL: 是",
    )

    assert result["action"] == "follow_up"


def test_classify_result_answerable_true_with_operation():
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content='''
        {"answerable": true, "operation": {"type": "sum", "field": "金额"}, "reason": "可直接对结果求和"}
    '''))]
    client = MagicMock()
    client.chat.completions.create.return_value = response

    result = classify_result_answerable(
        client, "test-model", "对上面的结果求个合计",
        "已返回结果: 500 行，字段: 会员ID、金额；示例行: [{\"会员ID\": 1, \"金额\": 100}]",
    )

    assert result["answerable"] is True
    assert result["operation"]["type"] == "sum"
    assert result["operation"]["field"] == "金额"


def test_classify_result_answerable_false_when_needs_new_data():
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content='''
        {"answerable": false, "operation": null, "reason": "需要新的时间范围"}
    '''))]
    client = MagicMock()
    client.chat.completions.create.return_value = response

    result = classify_result_answerable(
        client, "test-model", "看下个月的数据",
        "已返回结果: 500 行，字段: 会员ID、金额；示例行: [{\"会员ID\": 1, \"金额\": 100}]",
    )

    assert result["answerable"] is False
    assert result["operation"] is None


def test_classify_result_answerable_falls_back_on_non_json():
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content="抱歉，无法解析为 JSON"))]
    client = MagicMock()
    client.chat.completions.create.return_value = response

    result = classify_result_answerable(client, "test-model", "分析一下", "已返回结果: 500 行，字段: 金额")

    assert result["answerable"] is False
    assert result["operation"] is None
    assert result["fallback"] is True
