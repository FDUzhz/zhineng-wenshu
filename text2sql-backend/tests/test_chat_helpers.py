"""
测试 chat.py 中面向用户的过程详情辅助函数。

说明：routers.chat 依赖 vanna 等重依赖，遵循 test_chat.py 的约定在函数内延迟导入。
"""

import pytest


def _helpers():
    from routers.chat import _brief_rule_name, _join_preview, build_evidence_summary
    return _brief_rule_name, _join_preview, build_evidence_summary


def test_brief_rule_name_splits_first_clause():
    brief, _, _ = _helpers()
    assert brief("销售订单必须按成交日期统计，且不得包含退货单。") == "销售订单必须按成交日期统计"


def test_brief_rule_name_handles_empty():
    brief, _, _ = _helpers()
    assert brief("") == "业务规则"
    assert brief(None) == "业务规则"


def test_brief_rule_name_truncates_long_single_clause():
    brief, _, _ = _helpers()
    name = brief("甲" * 80)
    assert len(name) == 25  # 24 字 + 省略号


def test_join_preview_limits():
    _, join, _ = _helpers()
    assert join(["A", "B", "C"], limit=5) == "A、B、C"
    assert join(["A", "B", "C", "D", "E", "F"], limit=5) == "A、B、C、D、E…"


def test_join_preview_filters_empty_and_none():
    _, join, _ = _helpers()
    assert join(["", "A", None, "B"]) == "A、B"
    assert join([]) == ""


def test_build_evidence_summary_shape():
    *_, summary = _helpers()
    assert summary(
        row_count=12,
        is_truncated=False,
        elapsed_time=0.345,
        sources=["订单表", None, "客户表"],
    ) == {
        "row_count": 12,
        "is_truncated": False,
        "elapsed_time": 0.34,
        "sources": ["订单表", "客户表"],
    }


def test_build_evidence_summary_caps_sources():
    *_, summary = _helpers()
    result = summary(
        row_count=0,
        is_truncated=True,
        elapsed_time=0,
        sources=[f"来源{i}" for i in range(8)],
    )
    assert len(result["sources"]) == 5
