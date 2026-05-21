"""
测试 SQL 生成管线核心流程：伪 SQL 拦截、正常流程、全轮次失败降级。
"""
import pytest
import pandas as pd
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
    assert result["sql"] is None
    assert "流失会员" in result.get("pseudo_message", "")


def test_pipeline_chat_intercept(mock_llm_client, mock_vanna):
    """伪 SQL CHAT 应被拦截。"""
    mock_llm_client.chat.completions.create.return_value = _make_generation_response(
        "SELECT 'CHAT: 请点击AI深度分析按钮'"
    )
    result = _call_pipeline(mock_llm_client, mock_vanna, "分析上面的数据")
    assert result["is_pseudo_sql"] is True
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


def test_strip_sql_fence_removes_markdown_newline():
    from routers.chat import strip_sql_fence

    raw = "```sql\nSELECT 1 AS val\n```"

    assert strip_sql_fence(raw) == "SELECT 1 AS val"


def test_dataframe_to_json_records_replaces_nan_with_none():
    from routers.chat import dataframe_to_json_records

    df = pd.DataFrame([{"value": float("nan"), "label": "x"}])

    assert dataframe_to_json_records(df) == [{"value": None, "label": "x"}]


def test_pipeline_repairs_sql_after_final_validation_error(mock_llm_client, mock_vanna):
    """真实方言校验失败后，应让 LLM 定向修复 SQL 并再次校验执行。"""
    mock_llm_client.chat.completions.create.side_effect = [
        _make_generation_response("```sql\nSELECT count() AS cnt FROM test\n```"),
        _make_syntax_review_response(passed=True, sql="SELECT count() AS cnt FROM test"),
        _make_repair_response("SELECT COUNT(*) AS cnt FROM test"),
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


def test_resolve_saved_data_source_reports_stale_default():
    from routers.chat import _resolve_saved_data_source

    source, reason = _resolve_saved_data_source({
        "default_data_source_id": "missing",
        "saved_data_sources": [{"id": "clickhouse_prod", "db_type": "clickhouse"}],
    })

    assert source is None
    assert reason == "default_data_source_not_found"


def _call_pipeline(mock_llm_client, mock_vanna, question, max_rounds=1):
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
    )
