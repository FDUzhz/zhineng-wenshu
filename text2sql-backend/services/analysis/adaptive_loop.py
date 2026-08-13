"""Deterministic, bounded Observe–Plan–Execute decisions after first data."""

from __future__ import annotations

from collections import Counter

import sqlglot
from sqlglot import exp


def plan_followup(
    question: str,
    rows: list[dict],
    schema: list[dict],
    profile: dict,
    *,
    has_replayable_query: bool,
) -> dict:
    """Choose at most one useful follow-up; never delegate bounds to an LLM."""
    if not rows:
        return {"action": "stop", "reason": "首批结果为空，继续自动查询缺少可靠依据", "max_steps": 0}
    flags = {item.get("code") for item in profile.get("quality_flags") or []}
    if "truncated" in flags and has_replayable_query:
        return {
            "action": "count_full_result",
            "title": "完整结果规模",
            "reason": "首批结果达到返回上限，补充统计完整结果规模以披露截断影响",
            "max_steps": 1,
        }
    high_null_fields = [
        field for field in profile.get("fields") or [] if float(field.get("null_ratio") or 0) >= 0.5
    ]
    if high_null_fields:
        return {
            "action": "derive_data_quality",
            "title": "数据完整性检查",
            "reason": "首批结果存在高空值字段，补充数据质量清单以约束最终结论",
            "field_ids": [field.get("field_id") for field in high_null_fields],
            "max_steps": 1,
        }
    numeric_fields = [field for field in profile.get("fields") or [] if field.get("numeric")]
    if len(rows) >= 3 and numeric_fields:
        return {
            "action": "derive_numeric_summary",
            "title": "关键数值范围",
            "reason": "首批结果包含多行数值，补充范围和均值便于识别差异与异常",
            "field_ids": [field.get("field_id") for field in numeric_fields[:8]],
            "max_steps": 1,
        }
    category_fields = [
        field for field in profile.get("fields") or []
        if field.get("logical_type") == "text" and 1 < int(field.get("distinct_count") or 0) <= 20
    ]
    if len(rows) >= 3 and category_fields:
        field = category_fields[0]
        return {
            "action": "derive_category_distribution",
            "title": f"{field.get('label') or field.get('field_id')}分布",
            "reason": "首批结果包含有限分类值，补充分布帮助识别集中度",
            "field_ids": [field.get("field_id")],
            "max_steps": 1,
        }
    return {"action": "stop", "reason": "首批结果已足以回答，继续执行预期收益较低", "max_steps": 0}


def build_full_count_query(original_sql: str, dialect: str) -> str:
    if not original_sql:
        raise ValueError("缺少可重放查询")
    base = sqlglot.parse_one(original_sql, read=dialect or None)
    if not isinstance(base, (exp.Select, exp.Union)):
        raise ValueError("只允许基于只读查询补充统计")
    base.set("limit", None)
    base.set("order", None)
    count_expression = exp.alias_(exp.Count(this=exp.Star()), "总记录数", quoted=True)
    return exp.select(count_expression).from_(base.subquery("_adaptive_base")).sql(dialect=dialect or None)


def execute_derived_followup(decision: dict, rows: list[dict], profile: dict) -> list[dict]:
    action = decision.get("action")
    fields = {field.get("field_id"): field for field in profile.get("fields") or []}
    if action == "derive_data_quality":
        return [{
            "字段": fields[field_id].get("label") or field_id,
            "空值比例": fields[field_id].get("null_ratio"),
            "非空去重值数": fields[field_id].get("distinct_count"),
        } for field_id in decision.get("field_ids") or [] if field_id in fields]
    if action == "derive_numeric_summary":
        return [{
            "指标": fields[field_id].get("label") or field_id,
            "最小值": fields[field_id]["numeric"].get("min"),
            "最大值": fields[field_id]["numeric"].get("max"),
            "平均值": fields[field_id]["numeric"].get("avg"),
        } for field_id in decision.get("field_ids") or [] if field_id in fields and fields[field_id].get("numeric")]
    if action == "derive_category_distribution":
        field_id = (decision.get("field_ids") or [None])[0]
        counts = Counter(str(row.get(field_id)) for row in rows if row.get(field_id) not in {None, ""})
        return [{"分类": value, "记录数": count} for value, count in counts.most_common(10)]
    return []
