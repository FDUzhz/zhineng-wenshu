"""Safe structured filtering for immutable result artifacts."""

from __future__ import annotations

from typing import Any
import datetime
import math
import re

import sqlglot
from sqlglot import exp


TEXT_OPERATORS = ["eq", "neq", "in", "not_in", "contains", "is_null", "is_not_null"]
NUMBER_OPERATORS = ["eq", "neq", "in", "not_in", "between", "gt", "gte", "lt", "lte", "is_null", "is_not_null"]
DATE_OPERATORS = ["eq", "neq", "in", "not_in", "between", "gt", "gte", "lt", "lte", "is_null", "is_not_null"]
SENSITIVE_FIELD_PATTERN = re.compile(
    r"password|passwd|secret|token|api.?key|email|e.?mail|phone|mobile|id.?card|密码|密钥|令牌|邮箱|电话|手机|身份证",
    re.IGNORECASE,
)


class InvalidArtifactFilter(ValueError):
    pass


def filterable_schema(schema: list[dict], *, allow_sensitive: bool = False) -> list[dict]:
    if allow_sensitive:
        return list(schema or [])
    return [
        field for field in schema or []
        if not SENSITIVE_FIELD_PATTERN.search(f"{field.get('field_id', '')} {field.get('label', '')}")
    ]


def _operators(logical_type: str) -> list[str]:
    if logical_type == "number":
        return NUMBER_OPERATORS
    if logical_type in {"date", "datetime", "time"}:
        return DATE_OPERATORS
    return TEXT_OPERATORS


def build_filter_schema(schema: list[dict], *, allow_sensitive: bool = False) -> dict:
    fields = []
    for field in filterable_schema(schema, allow_sensitive=allow_sensitive):
        logical_type = field.get("logical_type", "text")
        fields.append({
            "field_id": field.get("field_id"),
            "label": field.get("label") or field.get("field_id"),
            "logical_type": logical_type,
            "operators": _operators(logical_type),
        })
    return {"fields": fields}


def _parse_filter_date(value) -> datetime.datetime:
    if not isinstance(value, str) or len(value) > 40:
        raise InvalidArtifactFilter("日期筛选值必须是 ISO 日期字符串")
    try:
        parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        try:
            parsed = datetime.datetime.combine(datetime.date.fromisoformat(value.strip()), datetime.time.min)
        except ValueError:
            raise InvalidArtifactFilter("日期筛选值格式无效") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def _validate(filters: list[dict], schema: list[dict], max_date_range_days: int = 3660) -> dict[str, dict]:
    fields = {str(field.get("field_id")): field for field in schema or []}
    for condition in filters:
        field_id = str(condition.get("field_id") or "")
        if field_id not in fields:
            raise InvalidArtifactFilter(f"不可过滤字段：{field_id}")
        operator = condition.get("operator")
        allowed = _operators(fields[field_id].get("logical_type", "text"))
        if operator not in allowed:
            raise InvalidArtifactFilter(f"字段“{fields[field_id].get('label', field_id)}”不支持操作符 {operator}")
        value = condition.get("value")
        if operator not in {"is_null", "is_not_null"} and (value is None or value == ""):
            raise InvalidArtifactFilter("筛选条件缺少值")
        if operator in {"in", "not_in"} and (not isinstance(value, list) or not value or len(value) > 100):
            raise InvalidArtifactFilter("多选过滤值必须为 1～100 项")
        if operator == "between" and (not isinstance(value, list) or len(value) != 2):
            raise InvalidArtifactFilter("区间过滤必须提供两个边界值")
        if fields[field_id].get("logical_type") == "number" and operator not in {"is_null", "is_not_null"}:
            numeric_values = value if isinstance(value, list) else [value]
            if any(
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(float(item))
                for item in numeric_values
            ):
                raise InvalidArtifactFilter(f"字段“{fields[field_id].get('label', field_id)}”需要数字筛选值")
        if fields[field_id].get("logical_type") in {"date", "datetime", "time"} and operator not in {"is_null", "is_not_null"}:
            date_values = value if isinstance(value, list) else [value]
            parsed_dates = [_parse_filter_date(item) for item in date_values]
            if operator == "between":
                if parsed_dates[1] < parsed_dates[0]:
                    raise InvalidArtifactFilter("日期范围的结束值不能早于开始值")
                if (parsed_dates[1] - parsed_dates[0]).days > max_date_range_days:
                    raise InvalidArtifactFilter(f"日期范围不能超过 {max_date_range_days} 天")
        if operator == "contains" and (not isinstance(value, str) or len(value) > 200):
            raise InvalidArtifactFilter("包含过滤必须提供不超过 200 个字符的文本")
    return fields


def _compare(actual: Any, operator: str, expected: Any) -> bool:
    if operator == "is_null":
        return actual is None
    if operator == "is_not_null":
        return actual is not None
    if operator == "eq":
        return actual == expected
    if operator == "neq":
        return actual != expected
    if operator == "in":
        return actual in expected
    if operator == "not_in":
        return actual not in expected
    if operator == "contains":
        return expected.lower() in str(actual or "").lower()
    if actual is None:
        return False
    if operator == "between":
        return expected[0] <= actual <= expected[1]
    if operator == "gt":
        return actual > expected
    if operator == "gte":
        return actual >= expected
    if operator == "lt":
        return actual < expected
    if operator == "lte":
        return actual <= expected
    return False


def apply_view_filters(rows: list[dict], filters: list[dict], schema: list[dict], max_date_range_days: int = 3660) -> list[dict]:
    _validate(filters, schema, max_date_range_days)
    return [
        row for row in rows or []
        if all(_compare(row.get(condition["field_id"]), condition["operator"], condition.get("value")) for condition in filters)
    ]


def _sql_condition(condition: dict) -> exp.Expression:
    column = exp.column(condition["field_id"], table="_base", quoted=True)
    operator = condition["operator"]
    value = condition.get("value")
    if operator == "is_null":
        return column.is_(exp.Null())
    if operator == "is_not_null":
        return exp.Not(this=column.is_(exp.Null()))
    if operator == "eq":
        return column.eq(exp.convert(value))
    if operator == "neq":
        return column.neq(exp.convert(value))
    if operator == "in":
        return column.isin(*[exp.convert(item) for item in value])
    if operator == "not_in":
        return exp.Not(this=column.isin(*[exp.convert(item) for item in value]))
    if operator == "between":
        return column.between(exp.convert(value[0]), exp.convert(value[1]))
    if operator == "gt":
        return exp.GT(this=column, expression=exp.convert(value))
    if operator == "gte":
        return exp.GTE(this=column, expression=exp.convert(value))
    if operator == "lt":
        return exp.LT(this=column, expression=exp.convert(value))
    if operator == "lte":
        return exp.LTE(this=column, expression=exp.convert(value))
    if operator == "contains":
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = exp.Like(this=column, expression=exp.Literal.string(f"%{escaped}%"))
        return exp.Escape(this=like, expression=exp.Literal.string("\\"))
    raise InvalidArtifactFilter(f"不支持的过滤操作符：{operator}")


def build_filtered_query(
    original_sql: str,
    filters: list[dict],
    schema: list[dict],
    dialect: str,
    max_limit: int,
    max_date_range_days: int = 3660,
) -> str:
    _validate(filters, schema, max_date_range_days)
    if not original_sql:
        raise InvalidArtifactFilter("该结果缺少可重放查询，只能使用当前视图过滤")
    try:
        base = sqlglot.parse_one(original_sql, read=dialect or None)
    except Exception as exc:
        raise InvalidArtifactFilter("原查询无法安全解析，只能使用当前视图过滤") from exc
    if not isinstance(base, (exp.Select, exp.Union)):
        raise InvalidArtifactFilter("只允许过滤只读查询结果")
    base.set("limit", None)
    predicate = None
    for condition in filters:
        current = _sql_condition(condition)
        predicate = current if predicate is None else exp.and_(predicate, current)
    query = exp.select("*").from_(base.subquery("_base")).where(predicate).limit(max_limit)
    return query.sql(dialect=dialect or None)
