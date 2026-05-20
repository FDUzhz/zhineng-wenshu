"""Tests for lightweight conversation context gate helpers."""

from services.context_gate import compact_history_for_context_gate, has_obvious_context_dependency


def test_obvious_context_dependency_markers():
    assert has_obvious_context_dependency("那如果是今年呢") is True
    assert has_obvious_context_dependency("继续按门店拆一下") is True


def test_standalone_query_has_no_obvious_marker():
    assert has_obvious_context_dependency("统计今年新增会员数量") is False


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
