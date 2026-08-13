"""Create an immutable child run for semantic downstream recomputation."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from core.models import AnalysisRun, AnalysisStep, ResultArtifact
from repositories.analysis import append_event, create_run


OPERATOR_LABELS = {
    "eq": "等于", "neq": "不等于", "in": "属于", "not_in": "不属于",
    "between": "介于", "gt": "大于", "gte": "大于等于", "lt": "小于", "lte": "小于等于",
    "contains": "包含", "is_null": "为空", "is_not_null": "不为空",
}


def _public_filter_lines(filters: list[dict], schema: list[dict]) -> list[str]:
    labels = {str(item.get("field_id")): item.get("label") or item.get("field_id") for item in schema or []}
    lines = []
    for condition in filters:
        field_id = str(condition.get("field_id") or "")
        operator = str(condition.get("operator") or "")
        value = condition.get("value")
        rendered = "" if operator in {"is_null", "is_not_null"} else json.dumps(value, ensure_ascii=False, default=str)
        lines.append(f"- {labels.get(field_id, field_id)} {OPERATOR_LABELS.get(operator, operator)} {rendered}".rstrip())
    return lines


def create_downstream_recompute_branch(
    db: Session,
    *,
    parent: AnalysisRun,
    filtered_artifact: ResultArtifact,
    filters: list[dict],
    impacted_step_ids: list[str],
    idempotency_key: str | None,
) -> AnalysisRun:
    """Branch instead of mutating original downstream results or replaying stale SQL."""
    if idempotency_key:
        existing = db.query(AnalysisRun).filter(
            AnalysisRun.tenant_id == parent.tenant_id,
            AnalysisRun.username == parent.username,
            AnalysisRun.idempotency_key == idempotency_key,
        ).first()
        if existing:
            return existing

    impacted_steps = db.query(AnalysisStep).filter(
        AnalysisStep.run_id == parent.id,
        AnalysisStep.id.in_(impacted_step_ids or ["__none__"]),
    ).order_by(AnalysisStep.created_at.asc()).all()
    filter_lines = _public_filter_lines(filters, filtered_artifact.schema_json or [])
    step_lines = [f"- {step.title}：{step.question or '根据新结果重新分析'}" for step in impacted_steps]
    title = (filtered_artifact.source_snapshot or {}).get("title") or "上游数据结果"
    question = "\n".join([
        f"请基于已筛选的「{title}」重新完成受影响的分析并生成新报告。",
        f"原始问题：{parent.question}",
        "已应用筛选条件：",
        *(filter_lines or ["- 使用已保存的筛选结果版本"]),
        "需要重新分析：",
        *(step_lines or ["- 综合结论与报告"]),
        "必须以新筛选范围为准，不得沿用旧下游结论。",
    ])
    child = create_run(
        db,
        tenant_id=parent.tenant_id,
        username=parent.username,
        session_id=parent.session_id,
        db_name=parent.db_name,
        question=question,
        trigger_mode="filter_recompute",
        policy_snapshot={**(parent.policy_snapshot or {}), "recompute_from": parent.id},
        context_snapshot={
            "recompute_from": parent.id,
            "filtered_artifact_id": filtered_artifact.id,
            "completed_artifact_ids": [filtered_artifact.id],
            "filter_spec": filters,
            "impacted_step_ids": impacted_step_ids,
            "artifact_preview": (filtered_artifact.preview_json or [])[:10],
        },
        idempotency_key=idempotency_key,
    )
    child.parent_run_id = parent.id
    child.root_run_id = parent.root_run_id or parent.id
    child.mode = "recompute"
    append_event(db, child, "run.created_for_filter_recompute", {
        "parent_run_id": parent.id,
        "filtered_artifact_id": filtered_artifact.id,
        "impacted_step_ids": impacted_step_ids,
        "message": "已创建筛选后的重算分支，原结果保持不变。",
    })
    append_event(db, parent, "run.filter_recompute_branched", {
        "child_run_id": child.id,
        "filtered_artifact_id": filtered_artifact.id,
        "impacted_step_ids": impacted_step_ids,
        "message": "已将受影响的分析转入独立重算分支。",
    })
    return child
