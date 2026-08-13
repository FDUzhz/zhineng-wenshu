"""Bounded, deterministic profiling for result artifacts."""

from __future__ import annotations

import datetime
import math
from collections import Counter
from numbers import Number


def _safe_number(value):
    if isinstance(value, bool) or not isinstance(value, Number):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _quantile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * ratio
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _safe_datetime(value) -> datetime.datetime | None:
    if isinstance(value, datetime.datetime):
        parsed = value
    elif isinstance(value, datetime.date):
        parsed = datetime.datetime.combine(value, datetime.time.min)
    elif isinstance(value, str) and len(value) >= 10:
        text = value.strip()
        if len(text) < 10 or text[4:5] != "-" or text[7:8] != "-":
            return None
        try:
            parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    elif not isinstance(value, datetime.datetime):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def _display_value(value) -> str:
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return str(value)


def _row_fingerprint(row: dict) -> tuple:
    return tuple(sorted((str(key), _display_value(value)) for key, value in row.items()))


def profile_artifact_rows(rows: list[dict], schema: list[dict], is_truncated: bool = False) -> dict:
    bounded = [row for row in (rows or [])[:5000] if isinstance(row, dict)]
    row_count = len(rows or [])
    duplicate_row_count = len(bounded) - len({_row_fingerprint(row) for row in bounded})
    fields = []
    quality_flags = []
    for field in schema or []:
        field_id = str(field.get("field_id") or "")
        values = [row.get(field_id) for row in bounded]
        non_null = [value for value in values if value is not None and value != ""]
        distinct = {str(value) for value in non_null}
        numbers = [number for value in non_null if (number := _safe_number(value)) is not None]
        dates = [date_value for value in non_null if (date_value := _safe_datetime(value)) is not None]
        top_values = Counter(_display_value(value) for value in non_null).most_common(10)
        profile = {
            "field_id": field_id,
            "label": field.get("label") or field_id,
            "logical_type": field.get("logical_type") or "text",
            "null_ratio": round(1 - len(non_null) / max(1, len(values)), 4),
            "distinct_count": len(distinct),
            "top_values": [{"value": value, "count": count} for value, count in top_values],
        }
        if numbers:
            p25 = _quantile(numbers, 0.25)
            p50 = _quantile(numbers, 0.50)
            p75 = _quantile(numbers, 0.75)
            iqr = p75 - p25
            outlier_count = sum(1 for value in numbers if iqr > 0 and (value < p25 - 1.5 * iqr or value > p75 + 1.5 * iqr))
            profile["numeric"] = {
                "min": min(numbers), "max": max(numbers),
                "avg": round(sum(numbers) / len(numbers), 6),
                "p25": round(p25, 6),
                "p50": round(p50, 6),
                "p75": round(p75, 6),
                "outlier_count": outlier_count,
            }
            if all(value == 0 for value in numbers):
                quality_flags.append({"code": "all_zero", "field_id": field_id, "severity": "warning"})
            if outlier_count:
                quality_flags.append({"code": "numeric_outliers", "field_id": field_id, "count": outlier_count, "severity": "info"})
        if field.get("logical_type") == "number" and len(numbers) != len(non_null):
            quality_flags.append({
                "code": "type_mismatch", "field_id": field_id,
                "count": len(non_null) - len(numbers), "severity": "warning",
            })
        if len(non_null) > 1 and len(distinct) == 1:
            quality_flags.append({"code": "constant_column", "field_id": field_id, "severity": "info"})
        if dates and len(dates) == len(non_null):
            profile["time_range"] = {
                "min": min(dates).isoformat(),
                "max": max(dates).isoformat(),
            }
        if profile["null_ratio"] >= 0.5:
            quality_flags.append({"code": "high_null_ratio", "field_id": field_id, "severity": "warning"})
        fields.append(profile)
    if not row_count:
        quality_flags.append({"code": "empty_result", "severity": "warning"})
    if is_truncated:
        quality_flags.append({"code": "truncated", "severity": "info"})
    if duplicate_row_count:
        quality_flags.append({"code": "duplicate_rows", "count": duplicate_row_count, "severity": "warning"})
    return {
        "profiled_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "row_count": row_count,
        "sample_size": len(bounded),
        "duplicate_row_count": duplicate_row_count,
        "is_sampled": row_count > len(bounded),
        "is_truncated": bool(is_truncated),
        "fields": fields,
        "quality_flags": quality_flags,
    }


def recommend_next_action(profile: dict) -> dict:
    codes = {item.get("code") for item in profile.get("quality_flags") or []}
    if "empty_result" in codes:
        return {"action": "clarify_or_adjust", "reason": "结果为空，需要调整条件或向用户说明范围"}
    if "truncated" in codes:
        return {"action": "offer_filter_or_supplement", "reason": "结果达到返回上限，应提示筛选或补查"}
    if "high_null_ratio" in codes:
        return {"action": "complete_with_warning", "reason": "部分字段空值较多，报告必须披露数据限制"}
    return {"action": "stop", "reason": "当前结果足以回答，避免无收益的继续查询"}
