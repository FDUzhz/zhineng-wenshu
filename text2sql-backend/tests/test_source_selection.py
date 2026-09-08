import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from services.analysis.source_selection import (
    actual_sources_for_sql,
    enrich_source_candidates,
    select_relevant_sources,
    select_relevant_sources_fast,
    sources_for_sql,
    tables_used_by_sql,
)


def _client(content: str):
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )
    return client


def test_llm_narrows_rag_candidates_to_minimum_relevant_set():
    candidates = [
        {"source_key": "orders", "display_name": "订单", "selection_columns": ["member_id", "amount"]},
        {"source_key": "members", "display_name": "会员", "selection_columns": ["id", "region"]},
        {"source_key": "coupons", "display_name": "优惠券", "selection_columns": ["id", "status"]},
    ]
    client = _client('''{"sources":[
      {"source_key":"orders","reason":"提供消费金额","required_for":"销售额","confidence":0.96},
      {"source_key":"members","reason":"提供会员地区","required_for":"地区分组","confidence":0.91}
    ]}''')

    selected, _ = select_relevant_sources(
        client=client, model="test", question="按地区统计会员销售额",
        candidates=candidates, max_sources=3,
    )

    assert [item["source_key"] for item in selected] == ["orders", "members"]
    assert all(item["status"] == "selected" for item in selected)


def test_configured_source_limit_above_twelve_reaches_the_llm_candidate_payload():
    candidates = [
        {"source_key": f"table_{index}", "display_name": f"表{index}", "selection_columns": ["id"]}
        for index in range(15)
    ]
    client = _client('{"sources":[{"source_key":"table_14","confidence":0.9}]}')

    selected, _ = select_relevant_sources(
        client=client, model="test", question="查询目标表", candidates=candidates, max_sources=20,
    )

    assert [item["source_key"] for item in selected] == ["table_14"]


def test_single_rag_candidate_is_still_judged_by_llm():
    candidates = [
        {"source_key": "orders", "display_name": "订单", "selection_columns": ["amount"]},
    ]
    client = _client('''{"sources":[
      {"source_key":"orders","reason":"提供销售金额","required_for":"销售额","confidence":0.95}
    ]}''')

    selected, response = select_relevant_sources(
        client=client, model="test", question="统计销售额",
        candidates=candidates, max_sources=3,
    )

    assert response is not None
    assert selected[0]["usage"]["selection"] == "llm"
    client.chat.completions.create.assert_called_once()


def test_llm_prompt_prioritizes_business_roles_and_configured_field_limit():
    candidates = [
        {"source_key": "orders", "display_name": "订单", "selection_columns": ["amount", "region", "status"]},
    ]
    client = _client('''{"sources":[
      {"source_key":"orders","relevant_fields":["amount","region","status"],"reason":"回答销售额","required_for":"指标","confidence":0.95}
    ]}''')

    selected, _ = select_relevant_sources(
        client=client,
        model="test",
        question="按区域统计销售额",
        candidates=candidates,
        max_relevant_fields=2,
    )

    prompt = client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
    assert "核心指标字段、统计口径字段、分组维度字段和筛选字段" in prompt
    assert "最多返回 2 个" in prompt
    assert selected[0]["matched_fields"] == ["amount", "region"]


def test_main_ask_pipeline_wires_llm_and_fast_source_selection():
    """Regression guard: 来源与字段选择优先走 LLM，fast 选择器仍保留供降级或其他流程使用。"""
    chat_path = Path(__file__).parents[1] / "services" / "chat_workflow.py"
    tree = ast.parse(chat_path.read_text(encoding="utf-8"))
    ask_node = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "run_ask_workflow"
    )
    referenced_names = {
        node.id for node in ast.walk(ask_node) if isinstance(node, ast.Name)
    }

    assert "select_relevant_sources" in referenced_names       # LLM 精选仍在非简单路径使用
    assert "_run_simple_fast" in referenced_names               # fast 路径由启发式预筛把关

    source = chat_path.read_text(encoding="utf-8")
    for event_name in (
        "rag_rule_retrieval_input",
        "rag_rule_vector_output",
        "rag_rule_hybrid_output",
        "rag_ddl_retrieval_input",
        "rag_ddl_vector_output",
        "rag_ddl_hybrid_output",
        "rag_source_selection_input",
        "rag_source_selection_output",
        "rag_prompt_ddl_output",
        "rag_prompt_ddl_ready",
    ):
        assert event_name in source
    assert "if not sql_related_ddl:" in source


def test_sql_cross_validation_replaces_semantic_guess_with_actual_tables():
    candidates = [
        {"source_key": "orders", "display_name": "订单"},
        {"source_key": "members", "display_name": "会员"},
        {"source_key": "coupons", "display_name": "优惠券"},
    ]
    sql = "WITH paid AS (SELECT member_id, amount FROM orders) SELECT * FROM paid JOIN members ON paid.member_id = members.id"

    assert tables_used_by_sql(sql, "sqlite") == {"orders", "members"}
    assert [item["source_key"] for item in sources_for_sql(candidates, sql, "sqlite")] == ["orders", "members"]


def test_sql_cross_validation_does_not_confirm_selected_table_when_sql_uses_another_table():
    selected = [{"source_key": "wrong_orders", "display_name": "错误订单表", "status": "selected"}]

    confirmed = sources_for_sql(selected, "SELECT count(*) FROM member_events", "sqlite")

    assert confirmed == []


def test_actual_sql_sources_adds_table_missing_from_selected_candidates():
    selected = [{"source_key": "wrong_orders", "display_name": "错误订单表", "status": "selected"}]

    confirmed = actual_sources_for_sql(
        selected,
        "SELECT count(*) FROM member_events",
        "sqlite",
        can_view_physical=True,
    )

    assert [item["source_key"] for item in confirmed] == ["member_events"]
    assert confirmed[0]["display_name"] == "member_events"
    assert confirmed[0]["status"] == "confirmed"
    assert confirmed[0]["usage"]["selection"] == "sql_actual"


def test_actual_sql_sources_prefers_discovered_business_label():
    candidates = [{"source_key": "member_events", "display_name": "会员事件明细"}]

    confirmed = actual_sources_for_sql(
        candidates,
        "SELECT count(*) FROM member_events",
        "sqlite",
        can_view_physical=False,
    )

    assert confirmed[0]["display_name"] == "会员事件明细"
    assert confirmed[0]["status"] == "confirmed"


def test_candidate_enrichment_supplies_columns_to_selector_only():
    ddl = "CREATE TABLE orders (id INT, amount DECIMAL); CREATE TABLE members (id INT, region TEXT);"
    candidates = [{"source_key": "orders"}, {"source_key": "members"}]

    enriched = enrich_source_candidates(ddl, candidates, "sqlite")

    assert enriched[0]["selection_columns"] == ["id", "amount"]
    assert enriched[1]["selection_columns"] == ["id", "region"]


def test_candidate_enrichment_and_llm_prompt_include_semantic_card():
    ddl = """CREATE TABLE mka_memberses (Id INT, StoreId INT, CreatedTime DATETIME);
/* 业务语义卡片
业务名称：会员主数据
适用问题：各门店新增会员数排行
不适用问题：异店扫码行为
可支持指标：新增会员数
可用维度：门店、注册时间
*/"""
    enriched = enrich_source_candidates(ddl, [{"source_key": "mka_memberses"}], "sqlite")
    assert enriched[0]["semantic_card"]["metrics"] == ["新增会员数"]

    client = _client('{"sources":[{"source_key":"mka_memberses","confidence":0.9}]}')
    select_relevant_sources(
        client=client, model="test", question="各门店本月新增会员数排行是怎样的？",
        candidates=enriched,
    )
    prompt = client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
    assert '"use_cases": ["各门店新增会员数排行"]' in prompt
    assert '"exclusions": ["异店扫码行为"]' in prompt


def test_fast_selection_uses_rag_order_and_promotes_required_tables():
    candidates = [
        {"source_key": "orders", "display_name": "订单"},
        {"source_key": "members", "display_name": "会员"},
        {"source_key": "coupons", "display_name": "优惠券"},
    ]

    selected = select_relevant_sources_fast(
        candidates=candidates,
        forced_tables={"members"},
        forbidden_tables={"coupons"},
        max_sources=2,
    )

    assert [item["source_key"] for item in selected] == ["members", "orders"]
    assert selected[0]["usage"]["selection"] == "business_rule"
    assert selected[1]["usage"]["selection"] == "rag_fast_path"
