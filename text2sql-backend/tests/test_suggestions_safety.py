"""
测试 AI 探索建议的信息安全红线：推荐问题不得泄露物理表名/字段名。

routers.chat 依赖 vanna 等重依赖，遵循 test_chat.py 的约定在函数内延迟导入。
"""

import pytest


class _FakeVn:
    def __init__(self, training_data):
        self._training = training_data

    def get_training_data(self):
        return self._training


def _safety_helpers():
    from routers.chat import (
        _collect_sensitive_identifiers,
        _strip_leaking_suggestions,
        _suggestions_identifier,
    )
    return _collect_sensitive_identifiers, _strip_leaking_suggestions, _suggestions_identifier


def test_suggestions_identifier_normalizes_quoting():
    _, _, ident = _safety_helpers()
    assert ident("`orders`") == "orders"
    assert ident("Orders") == "orders"
    assert ident('"order_detail"') == "order_detail"
    assert ident("[sales_order]") == "sales_order"


def test_strip_leaking_drops_table_and_column_names():
    _, strip, _ = _safety_helpers()
    suggestions = [
        {"title": "订单概览", "desc": "统计近30天订单总量"},
        {"title": "销售统计", "desc": "统计近30天 orders 的总金额"},
        {"title": "金额排行", "desc": "查询今年 amount 最高的前10名客户"},
    ]
    clean = strip(suggestions, {"orders", "amount", "customer_id"})
    assert [s["title"] for s in clean] == ["订单概览"]


def test_strip_leaking_respects_word_boundary():
    _, strip, _ = _safety_helpers()
    suggestions = [
        {"title": "金额明细", "desc": "统计近30天 amount 总和"},
        {"title": "总额分析", "desc": "统计近30天 total_amount 总和"},
        {"title": "销售分析", "desc": "统计近30天销售总金额"},
    ]
    clean = strip(suggestions, {"amount", "order"})
    # amount 作为整词出现即丢弃；total_amount 是独立标识符，不算 amount 泄露
    assert [s["title"] for s in clean] == ["总额分析", "销售分析"]


def test_strip_leaking_empty_identifiers_passes_all():
    _, strip, _ = _safety_helpers()
    suggestions = [{"title": "概览", "desc": "统计近30天订单量"}]
    assert strip(suggestions, set()) == suggestions


def test_strip_leaking_drops_non_dict_entries():
    _, strip, _ = _safety_helpers()
    clean = strip([{"title": "安全", "desc": "统计近30天订单量"}, None, "garbage"], {"orders"})
    assert len(clean) == 1


def test_collect_sensitive_identifiers_from_training_ddl():
    import pandas as pd

    collect, _, _ = _safety_helpers()
    training = pd.DataFrame([
        {
            "training_data_type": "ddl",
            "content": (
                "CREATE TABLE `sales_order` (\n"
                "  `id` BIGINT,\n"
                "  `order_amount` DECIMAL(10,2),\n"
                "  `customer_id` INT,\n"
                "  `x` INT\n"
                ");"
            ),
        },
        {"training_data_type": "rule", "content": "退货订单不计入销售额。"},
    ])
    vn = _FakeVn(training)
    ids = collect(vn, known_table_names=["sales_order"])
    assert "sales_order" in ids
    assert "id" in ids
    assert "order_amount" in ids
    assert "customer_id" in ids
    # 单字母列名忽略，避免误伤业务文案
    assert "x" not in ids
