"""Process a previous query's result data directly for follow-up questions.

When the semantic resolver classifies a follow-up as ``analyze_result``, the
answer can be produced from the data already returned by the previous query —
no new SQL generation, RAG retrieval or database re-planning is needed.

Deterministic operations (sum/avg/min/max/count/top/distribution) are pushed
down into a rewrite of the *previous* query so they run against the full
result, not against the system-appended ``LIMIT 500`` sample.  This module
only builds queries and composes prompts; execution and SSE delivery stay in
``routers/chat.py``.
"""

from __future__ import annotations

import datetime
import json
import math
from collections import Counter
from numbers import Number

import sqlglot
from sqlglot import exp

from services.analysis.artifact_profiler import profile_artifact_rows

ALLOWED_OPERATION_TYPES = {"sum", "avg", "min", "max", "count", "top", "distribution", "open_analysis"}
#: Sampling cap for open-ended analysis when the full result is large.
OPEN_ANALYSIS_SAMPLE_ROWS = 5000
#: Row budget shared with the report prompt builder.
PROMPT_SAMPLE_ROWS = 30

OPEN_ANALYSIS_FALLBACK = {"type": "open_analysis", "field": None, "group_by": None, "k": 10, "columns": []}


def actual_columns(rows) -> list[str]:
    if not rows or not isinstance(rows[0], dict):
        return []
    return [str(key) for key in rows[0].keys()]


def _is_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, Number):
        return False
    try:
        return math.isfinite(float(value))
    except Exception:
        return False


def _sortable(value):
    if _is_number(value):
        return float(value)
    return float("-inf")


def _format_number(value) -> str:
    try:
        number = float(value)
        if number.is_integer():
            return f"{int(number):,}"
        return f"{number:,.2f}"
    except Exception:
        return str(value)


def _resolve_field(hint, columns) -> str | None:
    """Resolve an LLM field hint against real columns, conservatively.

    Prefer an exact match; fall back to a *unique* substring match.  When the
    hint is ambiguous (matches multiple columns) or matches nothing, return
    ``None`` so the caller falls back to open_analysis instead of guessing a
    possibly-wrong column.
    """
    if not hint or not columns:
        return None
    normalized_hint = str(hint).strip().lower()
    exact = [column for column in columns if str(column).strip().lower() == normalized_hint]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    sub = [
        column for column in columns
        if normalized_hint and (normalized_hint in str(column).lower() or str(column).lower() in normalized_hint)
    ]
    if len(sub) == 1:
        return sub[0]
    return None


def sanitize_operation(hint, rows) -> dict:
    """Validate an LLM operation hint against the real result columns.

    The hint is only a suggestion: field names must resolve to actual columns,
    otherwise the operation falls back to open_analysis instead of trusting the
    model's guessed column.
    """
    columns = actual_columns(rows)
    if not columns:
        return dict(OPEN_ANALYSIS_FALLBACK)
    hint = hint or {}
    op_type = str(hint.get("type") or "open_analysis").strip().lower()
    if op_type not in ALLOWED_OPERATION_TYPES:
        op_type = "open_analysis"
    field = _resolve_field(hint.get("field"), columns)
    group_by = _resolve_field(hint.get("group_by"), columns)
    try:
        k = max(1, min(int(hint.get("k") or 10), 200))
    except Exception:
        k = 10
    if op_type in {"sum", "avg", "min", "max", "top"} and not field:
        op_type = "open_analysis"
    if op_type == "distribution" and not group_by:
        op_type = "open_analysis"
    return {"type": op_type, "field": field, "group_by": group_by, "k": k, "columns": columns}


def _wrap_previous_sql(unbounded_sql: str, dialect: str):
    """Wrap the previous (limit-stripped) query as a derived table."""
    base = sqlglot.parse_one(unbounded_sql, read=dialect or None)
    if not isinstance(base, (exp.Select, exp.Union)):
        raise ValueError("只能基于只读查询做结果处理")
    return base.subquery("_previous_result")


def _quoted_column(name: str):
    return exp.column(name, quoted=True)


def build_processing_sql(unbounded_sql: str, operation: dict, dialect: str) -> str:
    """Build the exact DB-side processing query for a deterministic operation."""
    op_type = operation.get("type")
    if op_type not in {"sum", "avg", "min", "max", "count", "top", "distribution"}:
        raise ValueError(f"不支持的确定性操作: {op_type}")
    inner = _wrap_previous_sql(unbounded_sql, dialect)
    dialect = dialect or None

    if op_type == "top":
        return (
            exp.select(exp.Star())
            .from_(inner)
            .order_by(_quoted_column(operation["field"]).desc())
            .limit(operation.get("k") or 10)
            .sql(dialect=dialect)
        )
    if op_type == "distribution":
        group_column = _quoted_column(operation["group_by"])
        count_alias = exp.alias_(exp.Count(this=exp.Star()), "记录数", quoted=True)
        return (
            exp.select(group_column, count_alias)
            .from_(inner)
            .group_by(group_column)
            .order_by(exp.column("记录数", quoted=True).desc())
            .limit(max(operation.get("k") or 10, 50))
            .sql(dialect=dialect)
        )
    if op_type == "count":
        agg = exp.alias_(exp.Count(this=exp.Star()), "记录数", quoted=True)
    else:
        field = _quoted_column(operation["field"])
        suffix = {
            "sum": "合计", "avg": "平均值", "min": "最小值", "max": "最大值",
        }[op_type]
        agg_cls = {"sum": exp.Sum, "avg": exp.Avg, "min": exp.Min, "max": exp.Max}[op_type]
        agg = exp.alias_(agg_cls(this=field), f"{operation['field']}{suffix}", quoted=True)
    return exp.select(agg).from_(inner).sql(dialect=dialect)


def build_count_sql(unbounded_sql: str, dialect: str) -> str:
    """Build ``SELECT COUNT(*)`` over the full previous result."""
    inner = _wrap_previous_sql(unbounded_sql, dialect)
    count_alias = exp.alias_(exp.Count(this=exp.Star()), "记录数", quoted=True)
    return exp.select(count_alias).from_(inner).sql(dialect=dialect or None)


def build_sample_sql(unbounded_sql: str, dialect: str, limit: int = OPEN_ANALYSIS_SAMPLE_ROWS) -> str:
    """Build a bounded sample over the full previous result."""
    inner = _wrap_previous_sql(unbounded_sql, dialect)
    return exp.select(exp.Star()).from_(inner).limit(limit).sql(dialect=dialect or None)


def compute_operation_over_rows(operation: dict, rows: list[dict]) -> list[dict]:
    """Python-side fallback when no replayable SQL is available.

    Only used when the previous result was not truncated, so the computation is
    still exact over the returned rows.
    """
    op_type = operation.get("type")
    if not rows:
        return []
    if op_type == "count":
        return [{"记录数": len(rows)}]
    if op_type in {"sum", "avg", "min", "max"}:
        field = operation.get("field")
        numbers = [float(row.get(field)) for row in rows if field and _is_number(row.get(field))]
        if not numbers:
            return []
        if op_type == "sum":
            return [{"合计": round(sum(numbers), 6)}]
        if op_type == "avg":
            return [{"平均值": round(sum(numbers) / len(numbers), 6)}]
        if op_type == "min":
            return [{"最小值": min(numbers)}]
        return [{"最大值": max(numbers)}]
    if op_type == "top":
        field = operation.get("field")
        ordered = sorted(rows, key=lambda r: _sortable(r.get(field)), reverse=True)[: operation.get("k") or 10]
        return ordered
    if op_type == "distribution":
        group_by = operation.get("group_by")
        counts = Counter(str(row.get(group_by)) for row in rows if row.get(group_by) not in (None, ""))
        return [{"分类": value, "记录数": count} for value, count in counts.most_common(operation.get("k") or 10)]
    return []


def deterministic_message(operation: dict, rows: list[dict]) -> tuple[str, str]:
    """Return (message, chart_suggestion) for a deterministic operation."""
    op_type = operation.get("type")
    if not rows:
        return "基于上一轮结果未得到可展示的数值。", "table"
    first = rows[0]
    values = [value for value in first.values() if value is not None and value != ""]
    value = values[0] if values else None
    if op_type in {"sum", "avg", "min", "max"}:
        verb = {"sum": "合计", "avg": "平均值", "min": "最小值", "max": "最大值"}[op_type]
        return f"按上一轮结果全量计算，{operation.get('field') or '目标指标'}的{verb}为 {_format_number(value)}。", "table"
    if op_type == "count":
        return f"上一轮结果全量共 {_format_number(value)} 条记录。", "table"
    if op_type == "top":
        return f"已按 {operation.get('field')} 降序取前 {len(rows)} 条。", "bar"
    if op_type == "distribution":
        return f"已按 {operation.get('group_by')} 统计记录数分布。", "pie"
    return "已基于上一轮结果完成分析。", "table"


def _infer_column_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, (datetime.datetime, datetime.date)):
        return "date"
    return "text"


def build_schema_from_rows(rows: list[dict]) -> list[dict]:
    if not rows or not isinstance(rows[0], dict):
        return []
    return [{
        "field_id": str(key),
        "label": str(key),
        "logical_type": _infer_column_type(value),
    } for key, value in rows[0].items()]


def profile_to_rows(profile: dict) -> list[dict]:
    """Turn a result profile into compact table rows for display."""
    rows = []
    for field in profile.get("fields") or []:
        numeric = field.get("numeric") or {}
        row = {
            "字段": field.get("label") or field.get("field_id"),
            "去重值数": field.get("distinct_count"),
            "空值率": field.get("null_ratio"),
        }
        if numeric:
            row["最小值"] = numeric.get("min")
            row["最大值"] = numeric.get("max")
            row["平均值"] = numeric.get("avg")
        rows.append(row)
    return rows


def _profile_to_lines(profile: dict) -> str:
    lines = []
    for field in profile.get("fields") or []:
        label = field.get("label") or field.get("field_id")
        row = f"- {label}：去重值 {field.get('distinct_count')} 个，空值率 {field.get('null_ratio')}"
        numeric = field.get("numeric")
        if numeric:
            row += f"，范围 [{numeric.get('min')}, {numeric.get('max')}]，均值 {numeric.get('avg')}"
        lines.append(row)
    return "\n".join(lines)


def _compact_cell(value, cell_limit: int = 80) -> str:
    if isinstance(value, str) and len(value) > cell_limit:
        return value[:cell_limit] + "…"
    return value


def _compact_rows(rows: list[dict], limit: int = PROMPT_SAMPLE_ROWS) -> list[dict]:
    return [
        {key: _compact_cell(value) for key, value in row.items()}
        for row in (rows or [])[:limit] if isinstance(row, dict)
    ]


def build_previous_result_prompt(
    query: str,
    rows: list[dict],
    full_row_count: int,
    is_sampled: bool,
    profile: dict,
) -> str:
    """Build a grounded analysis prompt over a previous query's full result."""
    bounded = _compact_rows(rows)
    profile_lines = _profile_to_lines(profile)
    scope_note = "，结果被截断，以下分析基于采样而非全量" if is_sampled else "，已覆盖全部结果"
    return f"""你是资深业务数据分析师。请基于上一轮查询结果的全量数据回答用户的追问。

用户追问：{query}

全量结果规模：{full_row_count} 行{scope_note}。

字段画像：
{profile_lines or '（无字段画像）'}

结果数据样本：
{json.dumps(bounded, ensure_ascii=False, default=str)}

输出要求：
1. 使用 Markdown，依次给出“核心结论”“数据列表”“详细分析”“数据限制”“建议行动”。
2. 所有数字只能来自上述样本与字段画像；数据不足时明确说明，不能推断不存在的事实。
3. 如果 is_sampled=true 或样本少于全量，必须明确说明分析基于采样，而非全量数据。
4. 不提 SQL、Prompt、模型内部过程等技术实现。
5. “数据限制”一节不超过 2 行。
"""
