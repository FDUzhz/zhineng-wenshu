"""Resolve numeric report claims to artifact cells or deterministic aggregates."""

from __future__ import annotations

import math
import re
from numbers import Number


NUMBER_PATTERN = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _claim_numbers(text: str) -> list[float]:
    text = re.sub(r"\[结果\d+\]", "", text or "")
    text = re.sub(r"^\s*\d+[.)、]\s*", "", text)
    values = []
    for match in NUMBER_PATTERN.finditer(text or ""):
        try:
            value = float(match.group().replace(",", ""))
        except ValueError:
            continue
        values.append(value)
        suffix = (text or "")[match.end():match.end() + 1]
        if suffix == "%":
            values.append(value / 100.0)
    return values


def _as_number(value):
    if isinstance(value, bool) or not isinstance(value, Number):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _matches(candidate: float, claim_values: list[float]) -> bool:
    return any(
        math.isclose(candidate, expected, rel_tol=1e-6, abs_tol=max(1e-9, abs(expected) * 1e-6))
        or round(candidate, 2) == round(expected, 2)
        for expected in claim_values
    )


def resolve_numeric_evidence(claim_text: str, artifacts: list) -> list[dict]:
    claim_values = _claim_numbers(claim_text)
    if not claim_values:
        return []
    evidence = []
    for artifact in artifacts:
        rows = artifact.data_json or []
        artifact_id = artifact.id
        if _matches(float(len(rows)), claim_values):
            evidence.append({
                "artifact_id": artifact_id, "kind": "aggregate",
                "operation": "row_count", "value": len(rows),
            })
        numeric_by_field: dict[str, list[tuple[int, float]]] = {}
        for row_index, row in enumerate(rows[:5000]):
            if not isinstance(row, dict):
                continue
            for field_id, raw_value in row.items():
                value = _as_number(raw_value)
                if value is None:
                    continue
                numeric_by_field.setdefault(str(field_id), []).append((row_index, value))
                if _matches(value, claim_values) and len(evidence) < 20:
                    evidence.append({
                        "artifact_id": artifact_id, "kind": "cell",
                        "row_index": row_index, "field_id": str(field_id), "value": raw_value,
                    })
        for field_id, values_with_rows in numeric_by_field.items():
            values = [item[1] for item in values_with_rows]
            aggregates = {
                "sum": sum(values),
                "avg": sum(values) / len(values),
                "min": min(values),
                "max": max(values),
                "count": len(values),
            }
            for operation, value in aggregates.items():
                if _matches(value, claim_values) and len(evidence) < 20:
                    evidence.append({
                        "artifact_id": artifact_id, "kind": "aggregate",
                        "operation": operation, "field_id": field_id,
                        "value": round(value, 8), "input_row_count": len(values),
                    })
        if len(evidence) >= 20:
            break
    # Stable de-duplication keeps persisted reports compact.
    unique = []
    seen = set()
    for item in evidence:
        key = tuple(sorted(item.items()))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique[:20]
