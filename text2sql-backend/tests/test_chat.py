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
