"""
测试 SQL 生成管线核心流程：伪 SQL 拦截、正常流程、全轮次失败降级。
"""
import pytest
import pandas as pd
import time
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock


def _make_syntax_review_response(passed=True, sql="SELECT 1 AS val", reason=""):
    """构造语法审查 LLM 的 JSON 返回值。"""
    import json
    resp = MagicMock()
    resp.choices = [MagicMock(message=MagicMock(content=json.dumps({
        "passed": passed,
        "sql": sql,
        "reason": reason or ("OK" if passed else "语法错误"),
    })))]
    return resp


def _make_generation_response(content: str):
    """构造 SQL 生成 LLM 的返回值。"""
    resp = MagicMock()
    resp.choices = [MagicMock(message=MagicMock(content=content))]
    return resp


def _make_repair_response(sql: str, repaired=True, reason="修复完成"):
    """构造 SQL 修复 LLM 的 JSON 返回值。"""
    import json
    resp = MagicMock()
    resp.choices = [MagicMock(message=MagicMock(content=json.dumps({
        "repaired": repaired,
        "sql": sql,
        "reason": reason,
    })))]
    return resp


def test_pipeline_clarify_intercept(mock_llm_client, mock_vanna):
    """伪 SQL CLARIFY 应被拦截并返回 is_pseudo_sql=True。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "SELECT 'CLARIFY: 请问您对【流失会员】的准确业务定义是什么？'"
    )
    result = _call_pipeline(mock_llm_client, mock_vanna, "查询流失会员")
    assert result["is_pseudo_sql"] is True
    assert result["pseudo_type"] == "clarify"
    assert result["error"] is None
    assert result["sql"] is None
    assert "流失会员" in result.get("pseudo_message", "")


def test_pipeline_chat_intercept(mock_llm_client, mock_vanna):
    """伪 SQL CHAT 应被拦截。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "SELECT 'CHAT: 请点击AI深度分析按钮'"
    )
    result = _call_pipeline(mock_llm_client, mock_vanna, "分析上面的数据")
    assert result["is_pseudo_sql"] is True
    assert result["pseudo_type"] == "chat"
    assert result["error"] is None
    assert result["sql"] is None


def test_pipeline_error_intercept(mock_llm_client, mock_vanna):
    """伪 SQL ERROR 应被拦截并返回错误信息。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "SELECT 'ERROR: 无法生成查询'"
    )
    result = _call_pipeline(mock_llm_client, mock_vanna, "查询不存在的数据")
    assert result["error"] is not None
    assert "无法生成查询" in result["error"]


def test_pipeline_successful_execution(mock_llm_client, mock_vanna):
    """正常 SQL 生成 + 语法审查 + 执行成功流程。"""
    mock_llm_client.chat.completions.create.side_effect = [
        _make_generation_response("<think>\n测试思考过程\n</think>\n```sql\nSELECT 1 AS val\n```"),
        _make_syntax_review_response(passed=True, sql="SELECT 1 AS val"),
    ]
    mock_df = pd.DataFrame([{"val": 1}])
    mock_vanna.run_sql.return_value = mock_df

    result = _call_pipeline(mock_llm_client, mock_vanna, "测试查询")
    assert result["error"] is None
    assert result["sql"] is not None
    assert result["data"] == [{"val": 1}]
    assert "测试思考过程" in result.get("thought_process", "")


def test_pipeline_all_rounds_fail(mock_llm_client, mock_vanna):
    """全部轮次失败时应返回错误。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "这是无法执行的 SQL: DROP TABLE test;"
    )
    mock_vanna.is_sql_safe.return_value = False

    result = _call_pipeline(mock_llm_client, mock_vanna, "测试查询", max_rounds=3)
    assert result["error"] is not None
    assert result["data"] == []


def test_pipeline_syntax_review_passed(mock_llm_client, mock_vanna):
    """语法审查通过后正常执行 SQL。"""
    mock_llm_client.chat.completions.create.side_effect = [
        _make_generation_response("```sql\nSELECT COUNT(*) AS cnt FROM test\n```"),
        _make_syntax_review_response(passed=True, sql="SELECT COUNT(*) AS cnt FROM test"),
    ]
    mock_df = pd.DataFrame([{"cnt": 42}])
    mock_vanna.run_sql.return_value = mock_df

    result = _call_pipeline(mock_llm_client, mock_vanna, "测试统计")
    assert result["error"] is None
    assert len(result["data"]) == 1


def test_pipeline_fast_path_skips_optional_llm_review(mock_llm_client, mock_vanna):
    """快速路径只跳过额外模型复审，仍会生成、校验并执行只读 SQL。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "```sql\nSELECT 1 AS val\n```"
    )
    mock_vanna.run_sql.return_value = pd.DataFrame([{"val": 1}])

    result = _call_pipeline(mock_llm_client, mock_vanna, "测试查询", enable_llm_review=False)

    assert result["error"] is None
    assert result["data"] == [{"val": 1}]
    assert mock_llm_client.chat.completions.create.call_count == 1
    assert not any(item["stage"] == "pipeline.llm_review_sql" for item in result["timings"])


def test_pipeline_pushes_validated_sql_before_optional_review(mock_llm_client, mock_vanna):
    events = []
    generation = _make_generation_response("```sql\nSELECT 1 AS val\n```")
    call_count = {"value": 0}

    def llm_response(**kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            return generation
        assert any(
            stage == "sql_validation" and detail.get("passed") and detail.get("sql")
            for stage, _message, detail in events
        )
        return _make_syntax_review_response(passed=True, sql="SELECT 1 AS val")

    mock_llm_client.chat.completions.create.side_effect = llm_response
    mock_vanna.run_sql.return_value = pd.DataFrame([{"val": 1}])

    result = _call_pipeline(
        mock_llm_client,
        mock_vanna,
        "测试查询",
        can_stream_sql_draft=True,
        on_progress=lambda stage, message, detail=None: events.append((stage, message, detail or {})),
        llm_timeout_sec=100,
        deadline_monotonic=time.monotonic() + 2,
    )

    assert result["error"] is None
    assert all(
        0 < call.kwargs["timeout"] <= 2
        for call in mock_llm_client.chat.completions.create.call_args_list
    )


def test_pipeline_passes_remaining_stage_time_to_llm(mock_llm_client, mock_vanna):
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "```sql\nSELECT 1 AS val\n```"
    )
    mock_vanna.run_sql.return_value = pd.DataFrame([{"val": 1}])

    result = _call_pipeline(
        mock_llm_client,
        mock_vanna,
        "测试查询",
        enable_llm_review=False,
        llm_timeout_sec=100,
        deadline_monotonic=time.monotonic() + 1,
    )

    assert result["error"] is None
    request_timeout = mock_llm_client.chat.completions.create.call_args.kwargs["timeout"]
    assert 0 < request_timeout <= 1


def test_real_client_wall_timeout_cancels_async_request(monkeypatch):
    from openai import OpenAI
    from routers import chat

    state = {"closed": False, "max_retries": None}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            state["max_retries"] = kwargs.get("max_retries")
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self.create)
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            state["closed"] = True

        async def create(self, **_kwargs):
            await asyncio.sleep(1)

    monkeypatch.setattr(chat, "AsyncOpenAI", FakeAsyncClient)
    client = OpenAI(
        api_key="test-key",
        base_url="https://example.invalid/v1",
        max_retries=0,
    )
    started = time.monotonic()

    with pytest.raises(TimeoutError):
        chat.create_chat_completion_with_wall_timeout(
            client,
            {"model": "test", "messages": [{"role": "user", "content": "test"}]},
            0.05,
        )

    assert time.monotonic() - started < 0.3
    assert state["max_retries"] == 0
    assert state["closed"] is True


def test_strip_sql_fence_removes_markdown_newline():
    from routers.chat import strip_sql_fence

    raw = "```sql\nSELECT 1 AS val\n```"

    assert strip_sql_fence(raw) == "SELECT 1 AS val"


def test_dataframe_to_json_records_replaces_nan_with_none():
    from routers.chat import dataframe_to_json_records

    df = pd.DataFrame([{"value": float("nan"), "label": "x"}])

    assert dataframe_to_json_records(df) == [{"value": None, "label": "x"}]


def test_empty_result_presentation_is_deterministic():
    from routers.chat import build_empty_result_presentation

    result = build_empty_result_presentation()

    assert result == {
        "title": "未查询到数据",
        "message": "本次查询未找到符合条件的数据。",
        "chart_suggestion": "table",
        "suggestions": [],
    }


def test_semantic_review_rejection_is_not_overridden_by_sql_parser(mock_llm_client):
    from routers.chat import review_sql_syntax_with_llm

    mock_llm_client.chat.completions.create.return_value = _make_syntax_review_response(
        passed=False,
        sql="SELECT COUNT(*) FROM orders",
        reason="用户要求销售额，SQL 却统计订单数",
    )

    result = review_sql_syntax_with_llm(
        client=mock_llm_client,
        model="gpt-4o-mini",
        sql="SELECT COUNT(*) FROM orders",
        dialect="sqlite",
        ddl="CREATE TABLE orders (amount REAL);",
        question="统计销售额",
    )

    assert result["passed"] is False


def test_semantic_review_uses_question_rules_and_only_referenced_ddl(mock_llm_client):
    from routers.chat import review_sql_syntax_with_llm

    mock_llm_client.chat.completions.create.return_value = _make_syntax_review_response(
        passed=True,
        sql="SELECT SUM(amount) FROM orders",
    )
    review_sql_syntax_with_llm(
        client=mock_llm_client,
        model="gpt-4o-mini",
        sql="SELECT SUM(amount) FROM orders",
        dialect="sqlite",
        ddl=(
            "CREATE TABLE orders (amount REAL);\n"
            "CREATE TABLE users (id INTEGER);"
        ),
        question="统计销售额",
        matched_rules=["销售额必须使用 orders 表的 amount 字段"],
    )

    prompt = mock_llm_client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
    assert "统计销售额" in prompt
    assert "销售额必须使用" in prompt
    assert "CREATE TABLE orders" in prompt
    assert "CREATE TABLE users" not in prompt


def test_validation_repair_receives_rules_and_referenced_ddl(mock_llm_client):
    from routers.chat import repair_sql_with_validation_error

    mock_llm_client.chat.completions.create.return_value = _make_repair_response(
        "SELECT SUM(amount) FROM orders"
    )
    repair_sql_with_validation_error(
        client=mock_llm_client,
        model="gpt-4o-mini",
        sql="SELECT SUM(amout) FROM orders",
        dialect="sqlite",
        validation_error="Unknown column amout",
        original_question="统计销售额",
        ddl=(
            "CREATE TABLE orders (amount REAL);\n"
            "CREATE TABLE users (id INTEGER);"
        ),
        matched_rules=["销售额使用 orders.amount"],
    )

    prompt = mock_llm_client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
    assert "销售额使用 orders.amount" in prompt
    assert "CREATE TABLE orders" in prompt
    assert "CREATE TABLE users" not in prompt


def test_force_refresh_cache_invalidation_does_not_touch_training_data():
    from routers.chat import (
        exact_sql_cache,
        get_cached_exact_sql,
        get_cached_rag_similar,
        invalidate_question_caches,
        set_cached_exact_sql,
        set_cached_rag_similar,
    )

    cache_key = "tenant::db::llm::question"
    set_cached_exact_sql(cache_key, "SELECT 1")
    set_cached_rag_similar(cache_key, [{"question": "q", "sql": "SELECT 1"}])

    invalidate_question_caches(cache_key)

    assert get_cached_exact_sql(cache_key) == ""
    assert get_cached_rag_similar(cache_key) is None
    assert cache_key not in exact_sql_cache


def test_pipeline_repairs_sql_after_final_validation_error(mock_llm_client, mock_vanna):
    """真实方言校验失败后，应让 LLM 定向修复 SQL 并再次校验执行。"""
    mock_llm_client.chat.completions.create.side_effect = [
        _make_generation_response("```sql\nSELECT count() AS cnt FROM test\n```"),
        _make_repair_response("SELECT COUNT(*) AS cnt FROM test"),
        _make_syntax_review_response(passed=True, sql="SELECT COUNT(*) AS cnt FROM test"),
    ]

    explain_calls = {"count": 0}

    def run_sql(sql):
        if sql.startswith("EXPLAIN SYNTAX"):
            explain_calls["count"] += 1
            if explain_calls["count"] == 1:
                raise Exception("ClickHouse syntax error")
            return pd.DataFrame()
        return pd.DataFrame([{"cnt": 42}])

    mock_vanna.run_sql.side_effect = run_sql

    from routers.chat import run_sql_generation_pipeline
    result = run_sql_generation_pipeline(
        question="测试统计",
        full_prompt="测试 prompt",
        tenant_vn=mock_vanna,
        llm_client=mock_llm_client,
        llm_model="gpt-4o-mini",
        dialect="clickhouse",
        max_rounds=1,
    )

    assert result["error"] is None
    assert result["sql"] == "SELECT COUNT(*) AS cnt FROM test"
    assert result["data"] == [{"cnt": 42}]
    assert explain_calls["count"] == 2
    stages = [item["stage"] for item in result["timings"]]
    assert stages.index("pipeline.validate_final_sql") < stages.index("pipeline.llm_repair_sql")
    assert stages.index("pipeline.llm_repair_sql") < stages.index("pipeline.llm_review_sql")


def test_pipeline_revalidates_sql_changed_by_final_review(mock_llm_client, mock_vanna):
    """LLM 审查改写最终 SQL 后，必须重新做真实方言校验。"""
    mock_llm_client.chat.completions.create.side_effect = [
        _make_generation_response("```sql\nSELECT count() AS cnt FROM test\n```"),
        _make_syntax_review_response(passed=True, sql="SELECT COUNT(*) AS cnt FROM test"),
    ]

    explain_sqls = []

    def run_sql(sql):
        if sql.startswith("EXPLAIN SYNTAX"):
            explain_sqls.append(sql)
            return pd.DataFrame()
        return pd.DataFrame([{"cnt": 42}])

    mock_vanna.run_sql.side_effect = run_sql

    from routers.chat import run_sql_generation_pipeline
    result = run_sql_generation_pipeline(
        question="测试统计",
        full_prompt="测试 prompt",
        tenant_vn=mock_vanna,
        llm_client=mock_llm_client,
        llm_model="gpt-4o-mini",
        dialect="clickhouse",
        max_rounds=1,
    )

    assert result["error"] is None
    assert result["sql"] == "SELECT COUNT(*) AS cnt FROM test"
    assert len(explain_sqls) == 2
    assert "count()" in explain_sqls[0]
    assert "COUNT(*)" in explain_sqls[1]
    assert any(item["stage"] == "pipeline.validate_reviewed_sql" for item in result["timings"])


def test_pipeline_adds_precise_ddl_after_missing_column_error(mock_llm_client, mock_vanna):
    """缺字段校验失败后，下一轮 prompt 应追加精准 DDL 补充。"""
    mock_llm_client.chat.completions.create.side_effect = [
        _make_generation_response("```sql\nSELECT count(UserId) AS cnt FROM mka_memberses\n```"),
        _make_repair_response("SELECT count(UserId) AS cnt FROM mka_memberses", repaired=False, reason="缺少字段信息"),
        _make_generation_response("```sql\nSELECT count(UserId) AS cnt FROM afe_scanqrcode_record\n```"),
        _make_syntax_review_response(passed=True, sql="SELECT count(UserId) AS cnt FROM afe_scanqrcode_record"),
    ]
    mock_vanna.get_training_data.return_value = pd.DataFrame([
        {
            "training_data_type": "ddl",
            "content": "CREATE TABLE `afe_scanqrcode_record` (\n  UserId Int32,\n  CreatedAt DateTime\n);",
        },
        {
            "training_data_type": "ddl",
            "content": "CREATE TABLE `unrelated_orders` (\n  OrderId Int32\n);",
        },
    ])

    explain_calls = {"count": 0}

    def run_sql(sql):
        if sql.startswith("EXPLAIN SYNTAX"):
            explain_calls["count"] += 1
            if explain_calls["count"] == 1:
                raise Exception("Missing columns: 'UserId'")
            return pd.DataFrame()
        return pd.DataFrame([{"cnt": 7}])

    mock_vanna.run_sql.side_effect = run_sql

    from services.sql_generation import run_sql_generation_pipeline
    result = run_sql_generation_pipeline(
        question="活跃会员数",
        full_prompt="测试 prompt\nCREATE TABLE `mka_memberses` (Id Int32);",
        tenant_vn=mock_vanna,
        llm_client=mock_llm_client,
        llm_model="gpt-4o-mini",
        dialect="clickhouse",
        max_rounds=2,
    )

    first_generation_messages = mock_llm_client.chat.completions.create.call_args_list[0].kwargs["messages"]
    second_generation_messages = mock_llm_client.chat.completions.create.call_args_list[2].kwargs["messages"]
    second_generation_prompt = second_generation_messages[1]["content"]
    assert [message["role"] for message in first_generation_messages] == ["system", "user"]
    assert first_generation_messages[0] == second_generation_messages[0]
    assert "执行错误后的精准补充表结构" in second_generation_prompt
    assert "afe_scanqrcode_record" in second_generation_prompt
    assert "unrelated_orders" not in second_generation_prompt
    assert result["error"] is None
    assert result["data"] == [{"cnt": 7}]


def test_pipeline_does_not_send_internal_name_error_to_sql_retry_loop(
    monkeypatch, mock_llm_client, mock_vanna,
):
    """Python 程序错误必须立即上抛，不得伪装成 SQL 执行错误让 LLM 重试。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "```sql\nSELECT 1 AS value\n```"
    )
    mock_vanna.run_sql.return_value = pd.DataFrame()

    def raise_internal_error(*_args, **_kwargs):
        raise NameError("internal helper is not defined")

    monkeypatch.setattr(
        "services.sql_generation.execute_sql_with_timeout", raise_internal_error
    )

    from services.sql_generation import run_sql_generation_pipeline
    with pytest.raises(NameError, match="internal helper is not defined"):
        run_sql_generation_pipeline(
            question="测试查询",
            full_prompt="测试 prompt",
            tenant_vn=mock_vanna,
            llm_client=mock_llm_client,
            llm_model="gpt-4o-mini",
            dialect="sqlite",
            max_rounds=3,
            enable_llm_review=False,
        )

    assert mock_llm_client.chat.completions.create.call_count == 1


def test_fix_clickhouse_sql_quotes_chinese_alias():
    from routers.chat import fix_clickhouse_sql

    sql = """
    SELECT COUNT(DISTINCT Id) AS 本月注册会员总数
    FROM mka_memberses
    WHERE CreatedTime >= dateTrunc('month', now())
    """

    fixed = fix_clickhouse_sql(sql)

    assert "AS `本月注册会员总数`" in fixed
    assert "FROM mka_memberses" in fixed


def test_fix_clickhouse_sql_keeps_ascii_alias_unquoted():
    from routers.chat import fix_clickhouse_sql

    fixed = fix_clickhouse_sql("SELECT COUNT(*) AS registered_member_count FROM mka_memberses")

    assert "AS registered_member_count" in fixed
    assert "`registered_member_count`" not in fixed


def test_extract_tables_with_customer_id_handles_clickhouse_engine_ddl():
    from routers.chat import extract_tables_with_column_from_ddl

    ddl = """
    CREATE TABLE ods.mka_memberses
    (
        `Id` String,
        `CustomerId` Int64,
        `CreatedTime` DateTime
    )
    ENGINE = MergeTree
    ORDER BY Id

    CREATE TABLE afe_activity
    (
        Id String,
        Name String
    )
    ENGINE = MergeTree
    ORDER BY Id
    """

    assert extract_tables_with_column_from_ddl(ddl) == {"mka_memberses"}


def test_auto_inject_tenant_isolation_matches_db_qualified_clickhouse_table():
    from routers.chat import auto_inject_tenant_isolation

    sql = "SELECT COUNT(*) AS cnt FROM ods.mka_memberses WHERE CreatedTime >= today()"

    fixed = auto_inject_tenant_isolation(
        sql,
        tenant_id="42",
        dialect="clickhouse",
        eligible_tables={"mka_memberses"},
    )

    assert fixed is not None
    assert "CustomerId" in fixed
    assert "'42'" in fixed


def test_auto_inject_tenant_isolation_does_not_warn_when_sql_already_isolated(capsys):
    from routers.chat import auto_inject_tenant_isolation

    sql = """
    SELECT COUNT(*) AS cnt
    FROM fengling20191112.afe_scanqrcode_record
    WHERE CustomerId = 42 AND IsFleeing = 1
    """

    fixed = auto_inject_tenant_isolation(
        sql,
        tenant_id="42",
        dialect="clickhouse",
        eligible_tables={"mka_memberses"},
    )

    captured = capsys.readouterr()
    assert fixed is not None
    assert "CustomerId" in fixed
    assert "SQL 已包含 CustomerId = 42" in captured.out
    assert "SQL 未引用带 CustomerId 的物理表" not in captured.out


def test_resolve_saved_data_source_prefers_default():
    from routers.chat import _resolve_saved_data_source

    settings = {
        "default_data_source_id": "clickhouse_prod",
        "saved_data_sources": [
            {"id": "mysql_demo", "db_type": "mysql"},
            {"id": "clickhouse_prod", "db_type": "clickhouse"},
        ],
    }

    source, reason = _resolve_saved_data_source(settings)

    assert reason == "default_data_source"
    assert source["db_type"] == "clickhouse"


def test_resolve_saved_data_source_falls_back_when_default_is_stale():
    from routers.chat import _resolve_saved_data_source

    source, reason = _resolve_saved_data_source({
        "default_data_source_id": "missing",
        "saved_data_sources": [{"id": "clickhouse_prod", "db_type": "clickhouse"}],
    })

    assert source["id"] == "clickhouse_prod"
    assert reason == "stale_default_fallback"


def test_saved_data_source_candidates_try_default_then_remaining_sources_once():
    from routers.chat import _saved_data_source_candidates

    settings = {
        "default_data_source_id": "mysql_prod",
        "saved_data_sources": [
            {"id": "clickhouse_demo", "db_type": "clickhouse"},
            {"id": "mysql_prod", "db_type": "mysql"},
            {"id": "sqlite_demo", "db_type": "sqlite"},
        ],
    }

    candidates = _saved_data_source_candidates(settings)

    assert [source["id"] for source, _ in candidates] == [
        "mysql_prod", "clickhouse_demo", "sqlite_demo"
    ]
    assert [reason for _, reason in candidates] == [
        "default_data_source", "saved_data_source_fallback", "saved_data_source_fallback"
    ]


def test_extract_rule_referenced_tables_handles_backticks_and_plain_table_suffix():
    from routers.chat import extract_rule_referenced_tables

    docs = [
        "[GLOBAL] 活跃会员必须使用 `afe_scanqrcode_record` 的 UserId 字段",
        "[GLOBAL] 订单统计优先使用 orders 表",
    ]

    assert extract_rule_referenced_tables(docs) == {"afe_scanqrcode_record", "orders"}


def test_extract_rule_referenced_tables_filters_columns_against_current_schema():
    from routers.chat import extract_rule_referenced_tables

    docs = [
        "新增会员使用 `mka_memberses`.`CreatedTime`，不使用 "
        "`mka_member_different_store_record`.`ScanCodeTime`",
    ]

    assert extract_rule_referenced_tables(
        docs,
        available_table_names={"mka_memberses", "mka_member_different_store_record"},
    ) == {"mka_memberses"}


def test_rule_table_constraints_distinguish_required_and_forbidden_tables():
    from routers.chat import extract_rule_table_constraints

    required, forbidden = extract_rule_table_constraints([
        "活跃会员必须使用 `afe_scanqrcode_record` 表",
        "严禁使用 `mka_memberses` 表统计活跃会员",
        "订单统计优先使用 orders 表",
    ])

    assert required == {"afe_scanqrcode_record"}
    assert forbidden == {"mka_memberses"}


def test_filter_ddl_to_tables_keeps_views_selected_by_rag():
    pytest.importorskip("structlog")
    from services.sql_generation import _filter_ddl_to_tables

    ddl = (
        "CREATE VIEW `analytics`.`v_aiagent_member_analysis` AS SELECT 1;\n"
        "CREATE TABLE `orders` (id INT);"
    )

    filtered = _filter_ddl_to_tables(ddl, {"v_aiagent_member_analysis"})

    assert "v_aiagent_member_analysis" in filtered
    assert "orders" not in filtered


def _call_pipeline(mock_llm_client, mock_vanna, question, max_rounds=1, **kwargs):
    """便捷包装：调用 SQL 生成管线。"""
    from routers.chat import run_sql_generation_pipeline
    return run_sql_generation_pipeline(
        question=question,
        full_prompt="测试 prompt",
        tenant_vn=mock_vanna,
        llm_client=mock_llm_client,
        llm_model="gpt-4o-mini",
        dialect="sqlite",
        max_rounds=max_rounds,
        **kwargs,
    )
