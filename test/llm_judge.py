"""LLM-as-judge for end-to-end TEXT2SQL evaluation (SQL + result semantics)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from openai import OpenAI

BACKEND_ENV = Path(__file__).resolve().parent.parent / "text2sql-backend" / ".env"


def _load_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _truncate_rows(rows: list[dict[str, Any]] | None, max_rows: int = 8) -> list[dict[str, Any]]:
    if not rows:
        return []
    return rows[:max_rows]


def _json_dumps_safe(payload: Any, max_chars: int = 12000) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "\n...[截断]..."


class LlmJudge:
    """Semantic evaluator for SQL and query results."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> None:
        env_file = _load_env_file(BACKEND_ENV)
        self.api_key = (
            api_key
            or os.getenv("EVAL_JUDGE_API_KEY")
            or os.getenv("LLM_API_KEY")
            or env_file.get("LLM_API_KEY")
        )
        self.base_url = (
            base_url
            or os.getenv("EVAL_JUDGE_BASE_URL")
            or os.getenv("LLM_BASE_URL")
            or env_file.get("LLM_BASE_URL")
            or "https://api.openai.com/v1"
        )
        self.model = (
            model
            or os.getenv("EVAL_JUDGE_MODEL")
            or os.getenv("LLM_MODEL_NAME")
            or env_file.get("LLM_MODEL_NAME")
            or "gpt-4o-mini"
        )
        self.temperature = temperature
        self._client: OpenAI | None = None

        if not self.api_key:
            raise ValueError(
                "未配置评测 Judge 模型：请设置 EVAL_JUDGE_API_KEY / LLM_API_KEY，"
                "或在 text2sql-backend/.env 中配置"
            )

    @property
    def client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(api_key=self.api_key, base_url=self.base_url)
        return self._client

    def _call_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content or ""
        match = re.search(r"\{[\s\S]*\}", content)
        if not match:
            return {
                "verdict": "uncertain",
                "score": 0,
                "reason": f"Judge 未返回 JSON: {content[:300]}",
                "issues": [],
            }
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            return {
                "verdict": "uncertain",
                "score": 0,
                "reason": "Judge JSON 解析失败",
                "issues": [content[:500]],
            }

    def judge_sql(
        self,
        *,
        question: str,
        gold_sql: str,
        ai_sql: str,
        gold_statements: list[dict[str, Any]] | None = None,
        ai_mode: str = "simple",
        note: str = "",
    ) -> dict[str, Any]:
        system_prompt = (
            "你是 Text2SQL 评测裁判。请判断「标准 SQL」与「AI 生成 SQL」在业务语义上是否等价。\n"
            "注意：\n"
            "1. 用户问题可能包含多个子问题；AI 可能拆成多条 SQL（complex 模式），只要整体能回答同一业务问题即可。\n"
            "2. 允许：列别名不同、LIMIT 追加、CustomerId 写法差异、表名带库名前缀、格式差异。\n"
            "3. 不允许：用错核心表、漏掉关键过滤（时间范围/租户/状态）、聚合维度错误、把会员指标做成积分指标等。\n"
            "4. 若标准 SQL 含多条语句，AI 可用多条 SQL 分别覆盖，不要求逐字一致。\n"
            "只输出 JSON："
            '{"verdict":"equivalent|partial|not_equivalent|uncertain","score":0-100,'
            '"reason":"简短中文说明","issues":["问题1","问题2"]}'
        )
        user_prompt = (
            f"【用户问题】\n{question}\n\n"
            f"【备注】\n{note or '无'}\n\n"
            f"【AI 模式】\n{ai_mode}\n\n"
            f"【标准 SQL（可能含多条）】\n{gold_sql}\n\n"
            f"【标准 SQL 拆分】\n{_json_dumps_safe(gold_statements or [])}\n\n"
            f"【AI 生成 SQL（可能含多条/子查询）】\n{ai_sql or '(无)'}\n"
        )
        result = self._call_json(system_prompt, user_prompt)
        result.setdefault("dimension", "sql")
        return result

    def judge_results(
        self,
        *,
        question: str,
        gold_bundle: list[dict[str, Any]],
        ai_bundle: dict[str, Any],
        note: str = "",
    ) -> dict[str, Any]:
        system_prompt = (
            "你是数据分析结果评测裁判。请判断 AI 查询结果是否足以正确回答用户问题，"
            "并与标准 SQL 执行结果在业务语义上一致。\n"
            "注意：\n"
            "1. 复杂问题允许 AI 拆成多个子结果集；可与标准的多条 SQL 结果分别对应。\n"
            "2. 不要求列名完全一致；关注指标含义、过滤范围、排序/TopN 逻辑。\n"
            "3. 若 AI 结果是明细而标准是汇总，但能从 AI 结果推出相同结论，可判 partial 或 equivalent。\n"
            "4. 若 AI 使用了错误数据源导致数值/维度明显不一致，判 not_equivalent。\n"
            "只输出 JSON："
            '{"verdict":"equivalent|partial|not_equivalent|uncertain","score":0-100,'
            '"reason":"简短中文说明","issues":["问题1"],"matched_aspects":["已覆盖的子问题"]}'
        )
        user_prompt = (
            f"【用户问题】\n{question}\n\n"
            f"【备注】\n{note or '无'}\n\n"
            f"【标准执行结果（按 SQL 语句分组，含行数与样例）】\n"
            f"{_json_dumps_safe(gold_bundle)}\n\n"
            f"【AI 执行结果（含 simple/complex 结构）】\n"
            f"{_json_dumps_safe(ai_bundle)}\n"
        )
        result = self._call_json(system_prompt, user_prompt)
        result.setdefault("dimension", "result")
        return result

    @staticmethod
    def verdict_label(verdict: str) -> str:
        mapping = {
            "equivalent": "语义一致",
            "partial": "部分一致",
            "not_equivalent": "不一致",
            "uncertain": "无法判定",
        }
        return mapping.get(verdict, verdict)


def build_gold_result_bundle(
    statements: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compact gold execution results for the judge."""
    bundle: list[dict[str, Any]] = []
    for index, item in enumerate(statements, start=1):
        bundle.append(
            {
                "index": index,
                "sql": item.get("sql", ""),
                "row_count": len(item.get("data") or []),
                "error": item.get("error"),
                "sample_rows": _truncate_rows(item.get("data")),
            }
        )
    return bundle


def build_ai_result_bundle(ask_data: dict[str, Any]) -> dict[str, Any]:
    """Compact AI execution results for the judge (supports complex sub_results)."""
    mode = ask_data.get("mode") or "simple"
    bundle: dict[str, Any] = {"mode": mode, "message": ask_data.get("message"), "sub_results": []}

    if mode == "complex":
        for index, sub in enumerate(ask_data.get("sub_results") or [], start=1):
            if not isinstance(sub, dict):
                continue
            rows = sub.get("data") or []
            bundle["sub_results"].append(
                {
                    "index": index,
                    "title": sub.get("title") or sub.get("query"),
                    "sql": sub.get("sql"),
                    "row_count": len(rows),
                    "error": sub.get("error"),
                    "sample_rows": _truncate_rows(rows),
                }
            )
    else:
        rows = ask_data.get("data") or []
        bundle["sub_results"] = [
            {
                "index": 1,
                "title": "main",
                "sql": ask_data.get("sql"),
                "row_count": len(rows),
                "error": ask_data.get("error"),
                "sample_rows": _truncate_rows(rows),
            }
        ]

    return bundle


def e2e_pass(
    sql_judge: dict[str, Any],
    result_judge: dict[str, Any],
    *,
    empty_result_pair: bool = False,
) -> bool:
    """Pass only when returned data is fully correct or a strong partial with SQL support."""
    result_verdict = result_judge.get("verdict")
    sql_verdict = sql_judge.get("verdict")
    result_score = _score_as_int(result_judge.get("score"))
    sql_score = _score_as_int(sql_judge.get("score"))

    if empty_result_pair:
        # 两边结果均为空时，result judge 已确认语义等价，优先信任
        if result_verdict == "equivalent" and result_score >= 90:
            return True
        if sql_verdict == "equivalent" and sql_score >= 90:
            return True
        if sql_verdict == "partial" and sql_score >= 80:
            return not _has_hard_sql_issue(sql_judge)
        return False

    if result_verdict == "equivalent" and result_score >= 90:
        return True

    strong_partial_result = result_verdict == "partial" and result_score >= 80
    if strong_partial_result and _has_missing_required_aspect(result_judge):
        return False
    supported_by_sql = sql_verdict in {"equivalent", "partial"} and sql_score >= 70
    return strong_partial_result and supported_by_sql


def _score_as_int(score: Any) -> int:
    try:
        return int(float(score))
    except (TypeError, ValueError):
        return 0


def _has_missing_required_aspect(judge: dict[str, Any]) -> bool:
    text_parts = [str(judge.get("reason") or "")]
    text_parts.extend(str(item) for item in judge.get("issues") or [])
    text = "\n".join(text_parts)
    return bool(re.search(r"缺失|缺少|遗漏|未覆盖|未能完成|漏掉", text))


def _has_hard_sql_issue(judge: dict[str, Any]) -> bool:
    text_parts = [str(judge.get("reason") or "")]
    text_parts.extend(str(item) for item in judge.get("issues") or [])
    text = "\n".join(text_parts)
    return bool(re.search(r"用错|错误|硬编码|缺陷|缺失|缺少|遗漏|未覆盖|漏掉|未按", text))
