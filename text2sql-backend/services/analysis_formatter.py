"""Helpers for building bounded, user-facing analysis requests."""

from __future__ import annotations

import json
from typing import Any


MAX_SIMPLE_ROWS = 100
MAX_SUB_RESULTS = 12
MAX_ROWS_PER_SUB_RESULT = 50


def _bounded_rows(value: Any, limit: int) -> list:
    if not isinstance(value, list):
        return []
    return value[:limit]


def normalize_analysis_inputs(data: list | None, sub_results: list | None) -> dict:
    """Return a bounded representation suitable for an LLM prompt.

    Operational fields such as SQL, internal prompts and exception details are
    deliberately excluded. The returned counts let the model disclose when it
    is reasoning from a bounded sample instead of silently implying full-data
    analysis.
    """
    simple_rows = _bounded_rows(data, MAX_SIMPLE_ROWS)
    normalized_sub_results = []

    for index, item in enumerate((sub_results or [])[:MAX_SUB_RESULTS], start=1):
        if not isinstance(item, dict):
            continue
        raw_rows = item.get("data") if isinstance(item.get("data"), list) else []
        normalized_sub_results.append({
            "id": item.get("id", index),
            "title": str(item.get("title") or f"分析结果 {index}")[:120],
            "query": str(item.get("query") or "")[:500],
            "status": "failed" if item.get("error") else "succeeded",
            "row_count": len(raw_rows),
            "is_sampled": len(raw_rows) > MAX_ROWS_PER_SUB_RESULT,
            "data": raw_rows[:MAX_ROWS_PER_SUB_RESULT],
        })

    return {
        "simple": {
            "row_count": len(data or []),
            "is_sampled": len(data or []) > MAX_SIMPLE_ROWS,
            "data": simple_rows,
        },
        "sub_results": normalized_sub_results,
        "omitted_sub_result_count": max(0, len(sub_results or []) - MAX_SUB_RESULTS),
    }


def build_analysis_prompt(query: str, data: list | None, sub_results: list | None) -> tuple[str, dict]:
    """Build a structured report prompt and return its bounded input summary."""
    normalized = normalize_analysis_inputs(data, sub_results)
    has_sub_results = bool(normalized["sub_results"])
    analysis_data = (
        {"mode": "multi_result", **normalized}
        if has_sub_results
        else {"mode": "single_result", "simple": normalized["simple"]}
    )

    prompt = f"""你是资深业务数据分析师。请基于下面已经执行完成的数据结果生成一份可核验的中文分析报告。

用户原始问题：{query}

结构化数据结果：
{json.dumps(analysis_data, ensure_ascii=False, default=str)}

输出要求：
1. 使用 Markdown，依次给出“核心结论”“数据列表”“详细分析”“数据限制”“建议行动”。
2. 多结果模式下逐项综合所有成功结果，不要只分析第一项；失败项须明确说明，禁止编造。
3. 所有数字只能来自输入数据；数据不足时明确说明，不能推断不存在的事实。
4. “数据列表”用简洁列表列出各结果标题、行数和关键数值。单结果引用为[结果1]；多结果按输入 id 引用为[结果N]。
5. 如果 is_sampled=true 或 omitted_sub_result_count>0，必须说明分析基于受限样本。
6. 不提 SQL、Prompt、模型内部过程等技术实现。
7. 每一条包含数字或比例的核心结论、详细分析必须在句末标明数据来源，例如“销售额为 100 万元。[结果1]”；无法引用时不要输出该数字。
"""
    return prompt, normalized
