"""Helpers for building bounded, user-facing analysis requests."""

from __future__ import annotations

import json
from typing import Any


# 为控制综合报告的生成耗时，限制嵌入 prompt 的样本规模并截断超长文本。
MAX_SIMPLE_ROWS = 30
MAX_SUB_RESULTS = 12
MAX_ROWS_PER_SUB_RESULT = 20
MAX_CELL_CHARS = 60


def _compact_row(row: Any, cell_limit: int = MAX_CELL_CHARS) -> Any:
    """截断行内超长文本单元格，压缩 prompt 体积、降低生成耗时。"""
    if not isinstance(row, dict):
        return row
    return {
        key: (val[:cell_limit] + "…" if isinstance(val, str) and len(val) > cell_limit else val)
        for key, val in row.items()
    }


def _bounded_rows(value: Any, limit: int) -> list:
    if not isinstance(value, list):
        return []
    return [_compact_row(row) for row in value[:limit]]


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
            "data": [_compact_row(row) for row in raw_rows[:MAX_ROWS_PER_SUB_RESULT]],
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


def build_analysis_prompt(
    query: str,
    data: list | None,
    sub_results: list | None,
    *,
    compact: bool = False,
) -> tuple[str, dict]:
    """Build a structured report prompt and return its bounded input summary."""
    normalized = normalize_analysis_inputs(data, sub_results)
    has_sub_results = bool(normalized["sub_results"])
    analysis_data = (
        {"mode": "multi_result", **normalized}
        if has_sub_results
        else {"mode": "single_result", "simple": normalized["simple"]}
    )

    output_requirements = """
输出要求：
1. 使用 Markdown，仅保留“核心结论”“关键发现”“限制与建议”三节。
2. 全文不超过 650 个中文字符：核心结论最多 3 条，关键发现最多 5 条，建议最多 3 条。
3. 多结果模式下综合所有成功结果；失败项只需简要说明，禁止编造。
4. 所有数字只能来自输入数据；包含数字或比例的句子必须在句末标明 [结果N]。
5. 如果 is_sampled=true 或 omitted_sub_result_count>0，必须在“限制与建议”中说明。
6. 不复述输入明细，不提 SQL、Prompt、模型内部过程。
""" if compact else """
输出要求：
1. 使用 Markdown，依次给出“核心结论”“数据列表”“详细分析”“数据限制”“建议行动”。
2. 多结果模式下逐项综合所有成功结果，不要只分析第一项；失败项须明确说明，禁止编造。
3. 所有数字只能来自输入数据；数据不足时明确说明，不能推断不存在的事实。
4. “数据列表”用简洁列表列出各结果标题、行数和关键数值。单结果引用为[结果1]；多结果按输入 id 引用为[结果N]。
5. 如果 is_sampled=true 或 omitted_sub_result_count>0，必须说明分析基于受限样本。
6. 不提 SQL、Prompt、模型内部过程等技术实现。
7. 每一条包含数字或比例的核心结论、详细分析必须在句末标明数据来源，例如“销售额为 100 万元。[结果1]”；无法引用时不要输出该数字。
8. 在保证可核验与完整的前提下尽量精炼，避免重复与冗长；“数据限制”一节不超过 2 行。
"""

    prompt = f"""你是资深业务数据分析师。请基于下面已经执行完成的数据结果生成一份可核验的中文分析报告。

用户原始问题：{query}

结构化数据结果：
{json.dumps(analysis_data, ensure_ascii=False, default=str)}

{output_requirements}
"""
    return prompt, normalized
