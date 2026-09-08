"""Pure-function tests for RAG retrieval helpers."""

from services.query_context import QueryContext, RetrievedContext
from services.rag_retriever import (
    build_ddl_log_payload,
    build_rule_log_payload,
    build_sql_search_corpus,
    build_similar_sql_hint,
    estimate_ddl_retrieval_quality,
    estimate_retrieval_confidence,
    estimate_rule_retrieval_quality,
    estimate_similar_sql_quality,
    extract_table_names_from_ddl,
    extract_ranked_table_names_from_ddl,
    _load_ddl_docs_from_training_data,
    filter_rule_docs_by_relevance,
    filter_sql_items_by_applicability,
    filter_similar_sql_items,
    filter_sql_items_by_relevance,
    hybrid_retrieve_ddl,
    hybrid_retrieve_rule_docs,
    load_training_records_from_collections,
    merge_sql_search_items,
    rank_ddl_candidates,
    rerank_sql_items,
    retrieve_related_ddl,
    retrieve_related_ddl_multi_intent,
    retrieve_similar_question_sql,
    schema_fingerprint,
    split_parallel_business_intents,
    upsert_sql_experience,
)


class _FakeCollection:
    def __init__(self, documents):
        self._documents = documents

    def get(self):
        return {"documents": self._documents, "ids": [str(i) for i, _ in enumerate(self._documents)]}


class _FakeQueryCollection:
    def __init__(self, documents, distances, metadatas=None):
        self.documents = documents
        self.distances = distances
        self.metadatas = metadatas or [{} for _ in documents]
        self.query_kwargs = None

    def count(self):
        return len(self.documents)

    def query(self, **kwargs):
        self.query_kwargs = kwargs
        return {
            "documents": [self.documents],
            "distances": [self.distances],
            "metadatas": [self.metadatas],
            "ids": [[str(i) for i in range(len(self.documents))]],
        }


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


def test_extract_ranked_table_names_preserves_ddl_order():
    ddl = "CREATE TABLE z_orders (id INT);\nCREATE VIEW a_clients AS SELECT 1;"

    assert extract_ranked_table_names_from_ddl(ddl) == ["z_orders", "a_clients"]


def test_load_ddl_docs_reads_ddl_collection_when_training_data_is_broken():
    class FakeVn:
        ddl_collection = _FakeCollection([
            "CREATE TABLE `bis_store` (CityName String -- 城市, StoreName String -- 门店名称);"
        ])

        def get_training_data(self):
            raise ValueError("bad sql training document")

    docs = _load_ddl_docs_from_training_data(FakeVn())

    assert len(docs) == 1
    assert "bis_store" in docs[0]


def test_load_training_records_keeps_malformed_sql_deletable():
    class FakeVn:
        sql_collection = _FakeCollection([
            '{"question": "门店数", "sql": "SELECT count(*) FROM bis_store"}',
            "SELECT count(*) FROM legacy_bad_sql",
        ])
        ddl_collection = _FakeCollection(["CREATE TABLE bis_store (StoreId Int32);"])
        documentation_collection = _FakeCollection(["[GLOBAL] 门店主数据使用 bis_store"])

    records = load_training_records_from_collections(FakeVn())

    assert [record["training_data_type"] for record in records] == [
        "sql",
        "sql",
        "ddl",
        "documentation",
    ]
    assert records[0]["question"] == "门店数"
    assert records[1]["id"] == "1"
    assert "training_data_error" in records[1]
    assert records[2]["content"].startswith("CREATE TABLE bis_store")


def test_load_training_records_marks_tables_and_views_from_ddl_collection():
    class FakeVn:
        ddl_collection = _FakeCollection([
            "CREATE TABLE dbo.bis_store (StoreId Int32);",
            "CREATE OR REPLACE VIEW dbo.v_city_store AS SELECT CityName FROM dbo.bis_store;",
            "CREATE MATERIALIZED VIEW mv_store_daily AS SELECT StoreId FROM bis_store;",
        ])

    records = load_training_records_from_collections(FakeVn(), "ddl")

    assert [(row["object_type"], row["object_name"]) for row in records] == [
        ("table", "bis_store"),
        ("view", "v_city_store"),
        ("view", "mv_store_daily"),
    ]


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


def test_hybrid_retrieve_ddl_includes_supplemental_views_with_qualified_names():
    ddl_corpus = [
        "CREATE VIEW `analytics`.`v_aiagent_member_analysis` AS SELECT MemberId, CustomerId, CreatedTime FROM members;",
        "CREATE VIEW `analytics`.`v_unrelated_product_analysis` AS SELECT ProductId FROM products;",
    ]

    ddl = hybrid_retrieve_ddl(
        "历史累计已注册会员数量",
        vector_ddl="",
        ddl_corpus=ddl_corpus,
        supplemental_table_names={"analytics.v_aiagent_member_analysis"},
    )

    assert "v_aiagent_member_analysis" in ddl
    assert "v_unrelated_product_analysis" not in ddl


def test_required_supplemental_table_cannot_be_pushed_out_of_top_k():
    noisy = """CREATE TABLE mka_member_different_store_record (MemberId INT, StoreId INT, CreatedTime DATETIME);
/* 业务语义卡片
适用问题：统计各门店本月会员数排行
*/"""
    members = "CREATE TABLE mka_memberses (Id INT, StoreId INT, CreatedTime DATETIME);"

    ddl = hybrid_retrieve_ddl(
        "统计各门店本月新增会员数排行情况",
        vector_ddl=noisy,
        ddl_corpus=[noisy, members],
        max_items=1,
        supplemental_table_names={"mka_member_different_store_record", "mka_memberses"},
        required_table_names={"mka_memberses"},
    )

    assert extract_table_names_from_ddl(ddl) == {"mka_memberses"}


def test_many_matching_columns_do_not_beat_applicable_table_semantics():
    wrong = """CREATE TABLE mka_member_different_store_record (
      MemberId INT, MemberStoreId INT, MemberStoreName STRING,
      StoreId INT, StoreName STRING, CreatedTime DATETIME
    );"""
    members = """CREATE TABLE mka_memberses (Id INT, StoreId INT, CreatedTime DATETIME);
/* 业务语义卡片
业务名称：会员主数据
适用问题：统计各门店本月新增会员数排行
可支持指标：新增会员数
可用维度：门店、注册时间
*/"""

    ddl = hybrid_retrieve_ddl(
        "统计各门店本月新增会员数排行情况",
        vector_ddl=wrong,
        ddl_corpus=[wrong, members],
        max_items=1,
    )

    assert extract_table_names_from_ddl(ddl) == {"mka_memberses"}


def test_ddl_ranking_keeps_keyword_matched_table_ahead_of_noisy_vector_results():
    vector_ddl = "\n".join(
        f"CREATE TABLE noise_{index} (Id String);" for index in range(10)
    )
    corpus = [
        "CREATE TABLE orders (Id String, Amount Decimal COMMENT '订单金额');",
        *[f"CREATE TABLE noise_{index} (Id String);" for index in range(10)],
    ]

    ranked = rank_ddl_candidates("本月订单金额", vector_ddl, corpus)

    assert ranked[0]["tables"] == {"orders"}
    selected = hybrid_retrieve_ddl("本月订单金额", vector_ddl, corpus, max_items=3)
    assert selected.count("CREATE TABLE orders") == 1


def test_ddl_ranking_corrects_wrong_vector_top1_for_city_store_count():
    wrong_vector = "CREATE TABLE lgs_fleeinggoodsrecords (CityName String COMMENT '扫码地城市名称');"
    corpus = [
        wrong_vector,
        (
            "CREATE TABLE bis_store ("
            "StoreId Int32 COMMENT '门店ID', "
            "StoreName String COMMENT '门店名称', "
            "CityName String COMMENT '城市'"
            ") COMMENT '门店主表';"
        ),
    ]

    selected = hybrid_retrieve_ddl("统计各城市下分别有多少家门店？", wrong_vector, corpus, max_items=1)

    assert "bis_store" in selected
    assert "lgs_fleeinggoodsrecords" not in selected


def test_ddl_ranking_matches_common_english_schema_names_from_chinese_query():
    wrong_vector = "CREATE TABLE lgs_fleeinggoodsrecords (CityName String);"
    corpus = [
        wrong_vector,
        "CREATE TABLE bis_store (StoreId Int32, StoreName String, CityName String);",
    ]

    ranked = rank_ddl_candidates("统计各城市下分别有多少家门店？", wrong_vector, corpus)

    assert ranked[0]["tables"] == {"bis_store"}


def test_vector_only_ddl_does_not_create_artificial_high_quality():
    selected = "CREATE TABLE unrelated (Id String);"

    assert estimate_ddl_retrieval_quality("订单金额", selected, selected) < 0.5


def test_extract_table_names_from_ddl_handles_quoted_names():
    ddl = """
    CREATE TABLE `mka_memberses` (Id String);
    CREATE TABLE "ord_orders" (Id String);
    CREATE OR REPLACE VIEW [v_member_summary] AS SELECT 1;
    """

    assert extract_table_names_from_ddl(ddl) == {"mka_memberses", "ord_orders", "v_member_summary"}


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


def test_hybrid_retrieve_rule_docs_prioritizes_exact_metric_title_over_dimension_hits():
    churn_rule = """[GLOBAL] ### M-004 · 流失会员数
**别名**: 沉默会员、不活跃会员、流失用户
**定义**: 注册会员中，最近一次扫码超过 90 天或从未扫码的会员数。
**统计维度**: 归属渠道（ClientId/StoreId）"""
    registered_rule = """[GLOBAL] ### M-001 · 注册会员数
**定义**: 历史累计注册会员总量。
**统计维度**: 归属经销商（ClientCode/ClientName）、门店、导购"""
    new_member_rule = """[GLOBAL] ### M-002 · 新增会员数
**定义**: 统计周期内首次完成注册的会员数量。
**统计维度**: 归属经销商（ClientCode/ClientName）、门店、导购"""
    dealer_transfer_rule = (
        "[GLOBAL] 经销商调拨规则：经销商 ClientId ClientCode ClientName，"
        "收货经销商 ClientId ClientCode ClientName，发货经销商 ClientId ClientCode ClientName。"
    )

    docs = hybrid_retrieve_rule_docs(
        "各经销商的流失会员数分别是多少？",
        [dealer_transfer_rule, registered_rule, new_member_rule, churn_rule],
        [dealer_transfer_rule, registered_rule, new_member_rule, churn_rule],
    )

    assert docs[0] == churn_rule
    assert docs == [churn_rule]
    payload = build_rule_log_payload(docs, query="各经销商的流失会员数分别是多少？")
    assert payload["rules"][0]["title"] == "流失会员数"
    assert payload["rules"][0]["exact_title_alias"] == 1


def test_hybrid_retrieve_rule_docs_preserves_vector_rank_as_tie_breaker():
    vector_docs = [
        "[GLOBAL] ### X-001 · alpha",
        "[GLOBAL] ### X-002 · beta",
    ]

    docs = hybrid_retrieve_rule_docs("完全无词汇命中", vector_docs, [])

    assert docs[:2] == vector_docs


def test_filter_rule_docs_by_relevance_removes_irrelevant_vector_candidates():
    docs = [
        "[GLOBAL] 流失会员必须使用 mka_memberses 表，按 LastLoginAt 判断",
        "[GLOBAL] 积分余额使用 TotalPoints - UsePoints",
    ]

    assert filter_rule_docs_by_relevance("完全无关的随机词", docs) == []


def test_filter_rule_docs_by_relevance_keeps_keyword_matches():
    docs = [
        "[GLOBAL] 流失会员必须使用 mka_memberses 表，按 LastLoginAt 判断",
        "[GLOBAL] 积分余额使用 TotalPoints - UsePoints",
    ]

    assert filter_rule_docs_by_relevance("流失会员有多少", docs) == [docs[0]]


def test_filter_sql_items_by_relevance_removes_irrelevant_vector_candidates():
    items = [
        {"question": "统计订单数", "sql": "SELECT count(*) FROM ord_orders"},
        {"question": "查询会员积分余额", "sql": "SELECT TotalPoints - UsePoints FROM members"},
    ]

    assert filter_sql_items_by_relevance("完全无关的随机词", items) == []


def test_filter_sql_items_by_relevance_keeps_question_and_sql_matches():
    items = [
        {"question": "统计订单数", "sql": "SELECT count(*) FROM ord_orders"},
        {"question": "查询会员积分余额", "sql": "SELECT TotalPoints - UsePoints FROM members"},
    ]

    assert filter_sql_items_by_relevance("订单数", items) == [items[0]]
    assert filter_sql_items_by_relevance("TotalPoints", items) == [items[1]]


def test_build_sql_search_corpus_includes_sql_content_from_training_rows():
    rows = [
        {
            "id": "sql_1",
            "training_data_type": "sql",
            "question": "查询会员积分余额",
            "content": "SELECT TotalPoints - UsePoints AS balance FROM members",
        },
        {
            "id": "doc_1",
            "training_data_type": "documentation",
            "content": "TotalPoints 是总积分",
        },
    ]

    corpus = build_sql_search_corpus(rows)

    assert corpus == [
        {
            "id": "sql_1",
            "question": "查询会员积分余额",
            "sql": "SELECT TotalPoints - UsePoints AS balance FROM members",
        }
    ]
    assert filter_sql_items_by_relevance("UsePoints", corpus) == corpus


def test_merge_sql_search_items_adds_keyword_corpus_when_vector_misses_sql_content():
    vector_items = [{"question": "统计订单数", "sql": "SELECT count(*) FROM ord_orders"}]
    keyword_corpus = [
        {"id": "sql_2", "question": "查询会员积分余额", "sql": "SELECT TotalPoints - UsePoints FROM members"}
    ]

    merged = merge_sql_search_items(vector_items, keyword_corpus)

    assert filter_sql_items_by_relevance("UsePoints", merged) == [keyword_corpus[0]]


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
        retrieval_quality={"ddl": 0.8, "rules": 0.5, "similar_sql": 0.6},
    )

    assert estimate_retrieval_confidence(ctx) == 0.71


def test_retrieval_confidence_does_not_increase_with_weak_rule_count():
    base = {
        "ddl": "CREATE TABLE orders (Id String);",
        "retrieval_quality": {"ddl": 0.8, "rules": 0.2},
    }
    one_rule = RetrievedContext(rule_docs=["弱相关规则"], **base)
    eight_rules = RetrievedContext(rule_docs=[f"弱相关规则{i}" for i in range(8)], **base)

    assert estimate_retrieval_confidence(one_rule) == estimate_retrieval_confidence(eight_rules)


def test_retrieval_quality_uses_relevance_and_source_agreement():
    query = "本月订单金额"
    ddl = "CREATE TABLE orders (Amount Decimal COMMENT '订单金额');"
    rule = "统计订单金额必须排除取消订单"

    ddl_quality = estimate_ddl_retrieval_quality(query, ddl, ddl)
    rule_quality = estimate_rule_retrieval_quality(query, [rule], [rule])
    similar_quality = estimate_similar_sql_quality(
        query,
        [{"question": "本月订单金额", "sql": "SELECT 1"}],
    )

    assert ddl_quality > 0.5
    assert rule_quality > 0.5
    assert similar_quality == 1.0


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


def test_scored_ddl_retrieval_drops_vector_results_beyond_distance_cutoff():
    class FakeVn:
        ddl_collection = _FakeQueryCollection(
            ["CREATE TABLE relevant (id INT);", "CREATE TABLE noise (id INT);"],
            [0.4, 1.8],
        )

        @staticmethod
        def generate_embedding(_question):
            return [0.1, 0.2]

    assert retrieve_related_ddl(FakeVn(), "订单", max_distance=1.2) == [
        "CREATE TABLE relevant (id INT);"
    ]


def test_scored_sql_retrieval_keeps_distance_and_metadata():
    document = '{"question":"本月订单数","sql":"SELECT count(*) FROM orders"}'

    class FakeVn:
        sql_collection = _FakeQueryCollection(
            [document], [0.3], [{"scope": "tenant", "tenant_id": "t1"}]
        )

        @staticmethod
        def generate_embedding(_question):
            return [0.1, 0.2]

    items = retrieve_similar_question_sql(FakeVn(), "订单数", store_scope="global")

    assert items[0]["question"] == "本月订单数"
    assert items[0]["vector_distance"] == 0.3
    assert items[0]["metadata"]["tenant_id"] == "t1"


def test_global_sql_ann_query_prefilters_scope_owner_source_dialect_and_review():
    document = '{"question":"订单数","sql":"SELECT count(*) FROM orders"}'

    class FakeVn:
        sql_collection = _FakeQueryCollection([document], [0.2])

        @staticmethod
        def generate_embedding(_question):
            return [0.1]

    retrieve_similar_question_sql(
        FakeVn(), "订单数", store_scope="global", tenant_id="t1",
        data_source_id="source-a", dialect="clickhouse",
    )

    where_text = str(FakeVn.sql_collection.query_kwargs["where"])
    assert "review_status" in where_text
    assert "t1" in where_text
    assert "source-a" in where_text
    assert "clickhouse" in where_text


def test_vector_query_error_fails_closed_instead_of_returning_unthresholded_items():
    class BrokenCollection:
        def count(self):
            return 1

        def query(self, **_kwargs):
            raise RuntimeError("vector store unavailable")

    class FakeVn:
        sql_collection = BrokenCollection()

        @staticmethod
        def generate_embedding(_question):
            return [0.1]

        @staticmethod
        def get_similar_question_sql(_question):
            raise AssertionError("unsafe fallback must not run")

    assert retrieve_similar_question_sql(FakeVn(), "订单数") == []


def test_global_sql_experience_requires_matching_applicability_metadata():
    base = {"question": "订单数", "sql": "SELECT count(*) FROM orders", "store_scope": "global"}
    items = [
        dict(base),
        {**base, "metadata": {"scope": "tenant", "tenant_id": "other", "db_name": "db", "dialect": "clickhouse", "review_status": "approved"}},
        {**base, "metadata": {"scope": "tenant", "tenant_id": "t1", "db_name": "other_db", "dialect": "clickhouse", "review_status": "approved"}},
        {**base, "metadata": {"scope": "tenant", "tenant_id": "t1", "db_name": "db", "dialect": "mysql", "review_status": "approved"}},
        {**base, "metadata": {"scope": "tenant", "tenant_id": "t1", "db_name": "db", "dialect": "clickhouse", "schema_fingerprint": "old", "review_status": "approved"}},
        {**base, "metadata": {"scope": "tenant", "tenant_id": "t1", "db_name": "db", "dialect": "clickhouse", "schema_fingerprint": "v1", "review_status": "rejected"}},
        {**base, "metadata": {"scope": "tenant", "tenant_id": "t1", "db_name": "db", "dialect": "clickhouse", "schema_fingerprint": "v1", "review_status": "approved"}},
    ]

    filtered = filter_sql_items_by_applicability(
        items,
        tenant_id="t1",
        db_name="db",
        dialect="clickhouse",
        current_schema_fingerprint="v1",
    )

    assert len(filtered) == 1
    assert filtered[0]["metadata"]["schema_fingerprint"] == "v1"


def test_legacy_local_sql_experience_remains_compatible():
    item = {"question": "订单数", "sql": "SELECT count(*) FROM orders", "store_scope": "local"}

    assert filter_sql_items_by_applicability(
        [item], tenant_id="t1", db_name="db", dialect="sqlite", current_schema_fingerprint="v1"
    ) == [item]


def test_sql_reranking_prefers_more_specific_question_over_input_order():
    items = [
        {"question": "本月会员数", "sql": "SELECT count(*) FROM members"},
        {"question": "本月活跃会员趋势", "sql": "SELECT count(*) FROM member_activity"},
    ]

    ranked = rerank_sql_items("本月活跃会员数是多少", items, min_relevance=0.2)

    assert ranked[0]["question"] == "本月活跃会员趋势"


def test_schema_fingerprint_is_independent_of_training_order():
    ddl_a = "CREATE TABLE a (id INT);"
    ddl_b = "CREATE TABLE b (id INT);"

    assert schema_fingerprint([ddl_a, ddl_b]) == schema_fingerprint([ddl_b, ddl_a])


def test_table_scoped_schema_fingerprint_ignores_unrelated_table_changes():
    orders = "CREATE TABLE orders (id INT);"
    users_v1 = "CREATE TABLE users (id INT);"
    users_v2 = "CREATE TABLE users (id INT, name TEXT);"

    assert schema_fingerprint([orders, users_v1], {"orders"}) == schema_fingerprint(
        [orders, users_v2], {"orders"}
    )


def test_sql_experience_upsert_writes_document_and_metadata_atomically():
    class Collection:
        def upsert(self, **kwargs):
            self.kwargs = kwargs

    class FakeVn:
        sql_collection = Collection()

        @staticmethod
        def generate_embedding(_document):
            return [0.1]

    vn = FakeVn()
    item_id = upsert_sql_experience(
        vn, "订单数", "SELECT count(*) FROM orders",
        {"scope": "tenant", "tenant_id": "t1", "review_status": "pending"},
    )

    assert item_id.startswith("sql-")
    assert vn.sql_collection.kwargs["metadatas"][0]["review_status"] == "pending"
    assert "订单数" in vn.sql_collection.kwargs["documents"][0]


def test_parallel_business_intents_keep_full_context_and_focus_each_metric():
    queries = split_parallel_business_intents("各经销商本月入库、出库、调拨、退货数量汇总")

    assert queries[0] == "各经销商本月入库、出库、调拨、退货数量汇总"
    assert any("重点业务项：出库" in query for query in queries)
    assert any("重点业务项：调拨" in query for query in queries)


def test_multi_intent_retrieval_fuses_ranked_results():
    class FakeVn:
        ddl_collection = _FakeQueryCollection(
            ["CREATE TABLE instore (id INT)", "CREATE TABLE outstore (id INT)"],
            [0.2, 0.3],
        )

        @staticmethod
        def generate_embedding(_question):
            return [0.1]

    result = retrieve_related_ddl_multi_intent(
        FakeVn(), "入库、出库数量", max_distance=1.0
    )

    assert result == ["CREATE TABLE instore (id INT)", "CREATE TABLE outstore (id INT)"]


def test_semantic_card_use_cases_promote_and_exclusions_remove_wrong_table():
    members = """CREATE TABLE mka_memberses (Id INT, StoreId INT, CreatedTime DATETIME);
/* 业务语义卡片
业务名称：会员主数据
适用问题：各门店新增会员数排行
可支持指标：新增会员数
可用维度：门店、注册时间
*/"""
    different_store = """CREATE TABLE mka_member_different_store_record (MemberId INT, StoreId INT, ScanTime DATETIME);
/* 业务语义卡片
业务名称：会员异店扫码记录
适用问题：异店扫码次数
不适用问题：各门店新增会员数排行
可支持指标：异店扫码次数
*/"""

    result = hybrid_retrieve_ddl(
        query="各门店本月新增会员数排行是怎样的？",
        vector_ddl=[different_store, members],
        ddl_corpus=[different_store, members],
        max_items=8,
    )

    assert "CREATE TABLE mka_memberses" in result
    assert "CREATE TABLE mka_member_different_store_record" not in result


def test_ddl_log_payload_joins_document_lists_and_reports_real_character_count():
    docs = ["CREATE TABLE members (id INT);", "CREATE TABLE stores (id INT);"]

    payload = build_ddl_log_payload(docs)

    assert payload["tables"] == ["members", "stores"]
    assert payload["ddl_chars"] == len("\n\n".join(docs))
    assert payload["ddl"] == "\n\n".join(docs)
    assert payload["ddl_truncated"] is False
