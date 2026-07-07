"""Pure-function tests for RAG retrieval helpers."""

from services.query_context import QueryContext, RetrievedContext
from services.rag_retriever import (
    build_similar_sql_hint,
    estimate_retrieval_confidence,
    extract_table_names_from_ddl,
    filter_similar_sql_items,
    hybrid_retrieve_ddl,
    hybrid_retrieve_rule_docs,
)


def test_hybrid_retrieve_ddl_merges_vector_and_keyword_matches():
    vector_ddl = "CREATE TABLE `mka_memberses` (\n  Id String,\n  CustomerId String\n);"
    ddl_corpus = [
        "CREATE TABLE `ord_orders` (\n  Id String,\n  MemberId String,\n  Amount Decimal -- 订单金额\n);",
        "CREATE TABLE `afe_activity` (\n  Id String,\n  Name String\n);",
    ]

    ddl = hybrid_retrieve_ddl("会员订单金额", vector_ddl, ddl_corpus)

    assert "mka_memberses" in ddl
    assert "ord_orders" in ddl
    assert "afe_activity" not in ddl


def test_hybrid_retrieve_ddl_accepts_vanna_list_output():
    vector_ddl = [
        "CREATE TABLE `mka_memberses` (\n  Id String,\n  CustomerId String\n);",
        "CREATE TABLE `member_login` (\n  MemberId String,\n  LoginAt DateTime -- 活跃登录时间\n);",
    ]

    ddl = hybrid_retrieve_ddl("本月活跃会员数是多少", vector_ddl, [])

    assert "mka_memberses" in ddl
    assert "member_login" in ddl


def test_hybrid_retrieve_ddl_includes_rule_supplemental_tables():
    vector_ddl = "CREATE TABLE `mka_memberses` (\n  Id String\n);"
    ddl_corpus = [
        "CREATE TABLE `afe_scanqrcode_record` (\n  UserId String,\n  CreatedAt DateTime\n);",
        "CREATE TABLE `unrelated_orders` (\n  Id String\n);",
    ]

    ddl = hybrid_retrieve_ddl(
        "本月活跃会员数是多少",
        vector_ddl,
        ddl_corpus,
        supplemental_table_names={"afe_scanqrcode_record"},
    )

    assert "mka_memberses" in ddl
    assert "afe_scanqrcode_record" in ddl
    assert "unrelated_orders" not in ddl


def test_extract_table_names_from_ddl_handles_quoted_names():
    ddl = """
    CREATE TABLE `mka_memberses` (Id String);
    CREATE TABLE "ord_orders" (Id String);
    """

    assert extract_table_names_from_ddl(ddl) == {"mka_memberses", "ord_orders"}


def test_filter_similar_sql_items_removes_cross_dialect_clickhouse_examples():
    current_ddl = "CREATE TABLE `orders` (Id String, CreatedAt DateTime);"
    similar_items = [
        {"question": "近7天订单", "sql": "SELECT * FROM orders WHERE CreatedAt >= DATE_SUB(NOW(), INTERVAL 7 DAY)"},
        {"question": "订单数", "sql": "SELECT count(*) FROM orders"},
    ]

    filtered = filter_similar_sql_items(similar_items, current_ddl, "clickhouse")

    assert len(filtered) == 1
    assert filtered[0]["question"] == "订单数"


def test_filter_similar_sql_items_removes_missing_tables():
    current_ddl = "CREATE TABLE `orders` (Id String);"
    similar_items = [
        {"question": "会员数", "sql": "SELECT count(*) FROM members"},
        {"question": "订单数", "sql": "SELECT count(*) FROM orders"},
    ]

    filtered = filter_similar_sql_items(similar_items, current_ddl, "mysql")

    assert [item["question"] for item in filtered] == ["订单数"]


def test_filter_similar_sql_items_returns_empty_without_ddl_tables():
    similar_items = [
        {"question": "订单数", "sql": "SELECT count(*) FROM orders"},
    ]

    assert filter_similar_sql_items(similar_items, "", "mysql") == []


def test_hybrid_retrieve_rule_docs_reranks_keyword_candidates():
    vector_docs = ["[GLOBAL] 全局架构说明"]
    keyword_docs = [
        "[GLOBAL] 流失会员必须使用 mka_memberses 表，按 LastLoginAt 判断",
        "[GLOBAL] 积分余额使用 TotalPoints - UsePoints",
    ]

    docs = hybrid_retrieve_rule_docs("流失会员有多少", vector_docs, keyword_docs)

    assert docs[0].startswith("[GLOBAL] 流失会员")


def test_filter_rule_docs_by_scope_keeps_tenant_rules_and_legacy_user_rules():
    from services.rag_retriever import _filter_rule_docs_by_scope

    docs = [
        "[TENANT:tenant_a] 企业 A 规则",
        "[TENANT:tenant_b] 企业 B 规则",
        "[USER:alice] Alice 旧个人规则",
        "[USER:bob] Bob 旧个人规则",
        "[GLOBAL] 全局规则",
        "未标记旧规则",
    ]

    filtered = _filter_rule_docs_by_scope(docs, username="alice", tenant_id="tenant_a")

    assert filtered == [
        "[TENANT:tenant_a] 企业 A 规则",
        "[USER:alice] Alice 旧个人规则",
        "[GLOBAL] 全局规则",
        "未标记旧规则",
    ]


def test_build_similar_sql_hint_is_few_shot_not_mandatory_copy():
    hint, item = build_similar_sql_hint(
        [{"question": "订单数", "sql": "SELECT count(*) FROM orders"}],
        actual_query="今年订单数",
        original_query="今年订单数",
        dialect="clickhouse",
    )

    assert item["question"] == "订单数"
    assert "few-shot" in hint
    assert "clickhouse" in hint


def test_retrieved_context_confidence_reflects_available_context():
    ctx = RetrievedContext(
        ddl="CREATE TABLE orders (Id String);",
        rule_docs=["规则"],
        similar_items=[{"question": "q", "sql": "SELECT 1"}],
        forced_table_candidates={"orders"},
    )

    assert estimate_retrieval_confidence(ctx) == 0.8


def test_query_context_trace_hides_isolation_customer_id():
    ctx = QueryContext(
        tenant_id="tenant",
        username="admin",
        role="admin",
        active_db_name="clickhouse: demo",
        active_db_type="clickhouse",
        selected_llm_id="llm",
        llm_model="model",
        isolation_customer_id="secret-customer",
    )

    trace = ctx.to_trace()
    assert "isolation_customer_id" not in trace
    assert trace["active_db_type"] == "clickhouse"
