"""Tests for conversation-context helper functions."""

from unittest.mock import MagicMock

from services.context_gate import (
    compact_history_for_context_gate,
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
