"""Bridge the existing /api/ask pipeline into durable analysis-run records."""

from __future__ import annotations

import hashlib
import json
import datetime

from core.db import SessionLocal
from core.models import AnalysisSource, AnalysisStep, ResultArtifact
from repositories.analysis import append_event, get_owned_run, new_id
from services.analysis.state_machine import TERMINAL_RUN_STATUSES, InvalidRunTransition, transition_run
from services.analysis.artifact_profiler import profile_artifact_rows, recommend_next_action
from services.analysis.telemetry import increment, observe
from services.analysis.metadata_security import encrypt_physical_name, source_storage_key
from services.sql_execution import clear_execution_scope


def _with_run(run_id: str | None, tenant_id: str, username: str):
    if not run_id:
        return None, None
    db = SessionLocal()
    run = get_owned_run(db, run_id, tenant_id, username)
    if not run:
        db.close()
        return None, None
    return db, run


def _compat_source_id(source: dict) -> str:
    """Return a deterministic identity for non-durable SSE source updates."""
    physical_name = str(
        source.get("internal_physical_name")
        or source.get("physical_name")
        or source.get("source_key")
        or source.get("display_name")
        or "unknown"
    ).strip().lower()
    digest = hashlib.sha256(physical_name.encode("utf-8")).hexdigest()[:16]
    return f"compat-src-{digest}"


def mark_run_status(run_id: str | None, tenant_id: str, username: str, target: str, message: str) -> None:
    db, run = _with_run(run_id, tenant_id, username)
    if not run:
        return
    try:
        transition_run(run, target)
        append_event(db, run, "run.status_changed", {"status": target, "message": message})
        db.commit()
        if target == "FAILED":
            increment("analysis_runs_failed_total")
    except InvalidRunTransition:
        db.rollback()
    finally:
        db.close()


def record_sources(
    run_id: str | None,
    tenant_id: str,
    username: str,
    sources: list[dict],
) -> list[dict]:
    db, run = _with_run(run_id, tenant_id, username)
    if not run:
        # Compatibility requests do not have a durable run, but their source
        # previews still need a stable in-stream identity.
        return [{**source, "id": source.get("id") or _compat_source_id(source)} for source in sources]
    public_sources = []
    try:
        for source in sources:
            physical_name = source.get("internal_physical_name") or source.get("physical_name") or source["source_key"]
            storage_key = source_storage_key(run.id, physical_name)
            existing = db.query(AnalysisSource).filter(
                AnalysisSource.run_id == run.id,
                AnalysisSource.source_key.in_([storage_key, source["source_key"]]),
            ).first()
            if not existing:
                existing = AnalysisSource(
                    id=new_id("src"),
                    run_id=run.id,
                    source_key=storage_key,
                    display_name=source["display_name"],
                    physical_name_encrypted=encrypt_physical_name(physical_name),
                    physical_name=None,
                    source_type=source.get("source_type", "table"),
                    reason=source.get("reason", ""),
                    matched_fields=source.get("matched_fields", []),
                    confidence=source.get("confidence"),
                    usage=source.get("usage", {}),
                    status=source.get("status", "candidate"),
                    preview_status=source.get("preview_status", "pending"),
                )
                db.add(existing)
                db.flush()
            else:
                existing.source_key = storage_key
                existing.physical_name_encrypted = existing.physical_name_encrypted or encrypt_physical_name(physical_name)
                existing.physical_name = None
            public_sources.append({
                "id": existing.id,
                "display_name": existing.display_name,
                "physical_name": source.get("physical_name"),
                "source_type": existing.source_type,
                "reason": existing.reason,
                "confidence": existing.confidence,
                "usage": existing.usage or {},
                "status": existing.status,
                "preview_status": existing.preview_status,
            })
        append_event(db, run, "sources.discovered", {
            "sources": public_sources,
            "message": f"已识别 {len(public_sources)} 个相关数据来源，系统正在继续分析。",
            "non_blocking": True,
        }, entity_type="source")
        db.commit()
        return public_sources
    finally:
        db.close()


def reconcile_sources(
    run_id: str | None,
    tenant_id: str,
    username: str,
    confirmed_sources: list[dict],
) -> list[dict]:
    """Persist the actual SQL source set while retaining rejected candidates for audit."""
    db, run = _with_run(run_id, tenant_id, username)
    if not run:
        return [
            {**source, "id": source.get("id") or _compat_source_id(source)}
            for source in confirmed_sources
        ]
    try:
        confirmed_keys = {
            source_storage_key(run.id, str(item.get("internal_physical_name") or item.get("physical_name") or item.get("source_key") or ""))
            for item in confirmed_sources
        }
        existing_by_key = {
            str(item.source_key): item
            for item in db.query(AnalysisSource).filter(AnalysisSource.run_id == run.id).all()
        }
        for key, existing in existing_by_key.items():
            if key not in confirmed_keys:
                existing.status = "not_used"
                existing.usage = {**(existing.usage or {}), "sql_verified": False}
        public_sources = []
        for source in confirmed_sources:
            physical_name = source.get("internal_physical_name") or source.get("physical_name") or source.get("source_key") or ""
            key = source_storage_key(run.id, str(physical_name))
            existing = existing_by_key.get(key)
            if not existing:
                existing = existing_by_key.get(str(source.get("source_key") or ""))
            if not existing:
                existing = AnalysisSource(
                    id=new_id("src"), run_id=run.id,
                    source_key=key,
                    display_name=source["display_name"],
                    physical_name_encrypted=encrypt_physical_name(str(physical_name)),
                    physical_name=None,
                    source_type=source.get("source_type", "table"),
                    preview_status=source.get("preview_status", "pending"),
                )
                db.add(existing)
                db.flush()
            else:
                existing.source_key = key
                existing.physical_name_encrypted = existing.physical_name_encrypted or encrypt_physical_name(str(physical_name))
                existing.physical_name = None
            existing.status = "confirmed"
            existing.reason = source.get("reason", existing.reason or "")
            existing.confidence = 1.0
            existing.usage = {**(existing.usage or {}), **(source.get("usage") or {}), "sql_verified": True}
            public_sources.append({
                "id": existing.id,
                "display_name": existing.display_name,
                "physical_name": source.get("physical_name"),
                "source_type": existing.source_type,
                "reason": existing.reason,
                "confidence": existing.confidence,
                "usage": existing.usage or {},
                "status": existing.status,
                "preview_status": existing.preview_status,
                "preview_artifact_id": existing.preview_artifact_id,
            })
        append_event(db, run, "sources.verified", {
            "sources": public_sources,
            "message": f"SQL 生成与安全审查已确认 {len(public_sources)} 个实际取数来源。",
        }, entity_type="source")
        db.commit()
        return public_sources
    finally:
        db.close()


def is_run_interrupted(run_id: str | None, tenant_id: str, username: str) -> bool:
    db, run = _with_run(run_id, tenant_id, username)
    if not run:
        return False
    try:
        return run.status in {"INTERRUPTING", "INTERRUPTED", "CANCELLING", "CANCELLED"}
    finally:
        db.close()


def mark_source_preview(
    run_id: str | None,
    tenant_id: str,
    username: str,
    source_id: str,
    *,
    status: str,
    artifact_id: str | None = None,
    message: str = "",
) -> None:
    db, run = _with_run(run_id, tenant_id, username)
    if not run:
        return
    try:
        source = db.query(AnalysisSource).filter(
            AnalysisSource.run_id == run.id,
            AnalysisSource.id == source_id,
        ).first()
        if not source:
            return
        source.preview_status = status
        if artifact_id:
            source.preview_artifact_id = artifact_id
        append_event(db, run, "source.preview_ready" if status == "ready" else "source.preview_updated", {
            "source_id": source.id,
            "preview_status": status,
            "preview_artifact_id": artifact_id,
            "message": message,
        }, entity_type="source", entity_id=source.id)
        db.commit()
    finally:
        db.close()


def _logical_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, (datetime.date, datetime.datetime)):
        return "datetime"
    if value is None:
        return "unknown"
    return "text"


def persist_pipeline_event(
    run_id: str | None,
    tenant_id: str,
    username: str,
    event_type: str,
    payload: dict,
) -> None:
    """Persist the legacy complex-engine plan as a recoverable DAG."""
    if event_type not in {"analysis_plan", "subtask_started", "subtask_result", "data_ready"}:
        return
    db, run = _with_run(run_id, tenant_id, username)
    if not run or run.status in TERMINAL_RUN_STATUSES:
        if db:
            db.close()
        return
    try:
        if event_type == "analysis_plan":
            steps = payload.get("steps") or []
            if not steps and payload.get("mode") == "simple":
                logic_steps = (payload.get("logic_plan") or {}).get("steps") or []
                steps = [{
                    "id": "query",
                    "title": "查询数据",
                    "detail": "；".join(str(item.get("detail") or item.get("label") or "") for item in logic_steps),
                    "dependencies": [],
                    "execution": "sql",
                }]
            run.plan_version = max(1, int(run.plan_version or 0) + 1)
            step_by_external_id = {}
            for item in steps:
                external_id = str(item.get("id") or len(step_by_external_id) + 1)
                logical_key = f"subtask:{external_id}" if payload.get("mode") == "complex" else "simple:query"
                step = db.query(AnalysisStep).filter(
                    AnalysisStep.run_id == run.id,
                    AnalysisStep.logical_key == logical_key,
                ).first()
                if not step:
                    step = AnalysisStep(
                        id=new_id("step"),
                        run_id=run.id,
                        logical_key=logical_key,
                        plan_version=run.plan_version,
                        step_type=item.get("execution") or "sql",
                        title=item.get("title") or f"步骤 {external_id}",
                        question=item.get("detail") or "",
                        status="PENDING",
                        dependencies=[],
                        execution_spec={"external_id": external_id},
                        idempotency_key=f"{run.id}:{run.plan_version}:{logical_key}",
                    )
                    db.add(step)
                    db.flush()
                step_by_external_id[external_id] = step
            for item in steps:
                external_id = str(item.get("id") or "")
                step = step_by_external_id.get(external_id)
                if not step:
                    continue
                step.dependencies = [
                    step_by_external_id[str(dep)].id
                    for dep in item.get("dependencies") or []
                    if str(dep) in step_by_external_id
                ]
                step.status = "BLOCKED" if step.dependencies else "READY"
            append_event(db, run, "plan.ready", {
                "plan_version": run.plan_version,
                "step_count": len(step_by_external_id),
                "message": f"分析计划已就绪，共 {len(step_by_external_id)} 个步骤。",
            }, entity_type="step")
        else:
            external_id = str(payload.get("id") or "")
            logical_key = f"subtask:{external_id}" if external_id else "simple:query"
            step = db.query(AnalysisStep).filter(
                AnalysisStep.run_id == run.id,
                AnalysisStep.logical_key == logical_key,
            ).first()
            if not step and event_type == "data_ready":
                step = AnalysisStep(
                    id=new_id("step"), run_id=run.id, logical_key=logical_key,
                    plan_version=max(1, int(run.plan_version or 1)), step_type="sql",
                    title=payload.get("title") or "查询结果", question=run.question,
                    status="RUNNING", dependencies=[],
                    execution_spec={}, idempotency_key=f"{run.id}:simple:query",
                )
                db.add(step)
                db.flush()
            if step:
                now = datetime.datetime.utcnow()
                if event_type == "subtask_started":
                    step.status = "RUNNING"
                    step.started_at = step.started_at or now
                else:
                    event_status = payload.get("status")
                    step.status = (
                        "FAILED" if event_status == "error"
                        else "SKIPPED" if event_status in {"clarification", "skipped"}
                        else "COMPLETED"
                    )
                    step.started_at = step.started_at or now
                    step.finished_at = now
                    step.safe_error_message = (
                        payload.get("error")
                        or payload.get("clarification_message")
                        or payload.get("skip_reason")
                    )
                    step.execution_spec = {
                        **(step.execution_spec or {}),
                        "row_count": payload.get("row_count", len(payload.get("data") or [])),
                        "data_preview": payload.get("data_preview") or (payload.get("data") or [])[:20],
                        "logic_plan": payload.get("logic_plan") or {},
                        "verification": payload.get("verification") or {},
                    }
                    # Unblock direct children once every dependency has completed.
                    all_steps = db.query(AnalysisStep).filter(AnalysisStep.run_id == run.id).all()
                    states = {item.id: item.status for item in all_steps}
                    for child in all_steps:
                        if child.status == "BLOCKED" and child.dependencies and all(
                            states.get(dep) == "COMPLETED" for dep in child.dependencies
                        ):
                            child.status = "READY"
                append_event(db, run, f"step.{step.status.lower()}", {
                    "step_id": step.id,
                    "logical_key": step.logical_key,
                    "status": step.status,
                    "row_count": (step.execution_spec or {}).get("row_count"),
                    "data_preview": (step.execution_spec or {}).get("data_preview", []),
                    "message": f"{step.title}：{'已完成' if step.status == 'COMPLETED' else '正在执行' if step.status == 'RUNNING' else '未完成'}",
                }, entity_type="step", entity_id=step.id)
        db.commit()
    finally:
        db.close()


def persist_adaptive_step(
    run_id: str | None,
    tenant_id: str,
    username: str,
    decision: dict,
    *,
    status: str,
    data_preview: list | None = None,
    safe_error_message: str | None = None,
) -> str | None:
    """Persist the single bounded follow-up and its dependency on first data."""
    db, run = _with_run(run_id, tenant_id, username)
    if not run or run.status in TERMINAL_RUN_STATUSES:
        if db:
            db.close()
        return None
    try:
        upstream = db.query(AnalysisStep).filter(
            AnalysisStep.run_id == run.id,
            AnalysisStep.logical_key == "simple:query",
        ).first()
        step = db.query(AnalysisStep).filter(
            AnalysisStep.run_id == run.id,
            AnalysisStep.logical_key == "adaptive:1",
        ).first()
        if not step:
            increment("analysis_adaptive_followups_total")
            run.plan_version = max(1, int(run.plan_version or 1) + 1)
            step = AnalysisStep(
                id=new_id("step"), run_id=run.id, logical_key="adaptive:1",
                plan_version=run.plan_version, step_type="adaptive",
                title=decision.get("title") or "补充分析",
                question=decision.get("reason") or "",
                status="RUNNING", dependencies=[upstream.id] if upstream else [],
                execution_spec={"decision": decision},
                idempotency_key=f"{run.id}:adaptive:1",
                started_at=datetime.datetime.utcnow(),
            )
            db.add(step)
            db.flush()
            append_event(db, run, "plan.revised", {
                "plan_version": run.plan_version,
                "added_step_id": step.id,
                "decision": decision,
                "message": f"首批数据已观察完成，追加一步“{step.title}”。",
            }, entity_type="step", entity_id=step.id)
        step.status = status
        step.safe_error_message = safe_error_message
        step.execution_spec = {
            **(step.execution_spec or {}),
            "decision": decision,
            "row_count": len(data_preview or []),
            "data_preview": (data_preview or [])[:20],
        }
        if status in {"COMPLETED", "FAILED", "SKIPPED"}:
            step.finished_at = datetime.datetime.utcnow()
        append_event(db, run, f"step.{status.lower()}", {
            "step_id": step.id,
            "logical_key": step.logical_key,
            "status": status,
            "decision": decision,
            "data_preview": (data_preview or [])[:20],
            "message": (
                f"补充步骤“{step.title}”已完成。"
                if status == "COMPLETED"
                else f"补充步骤“{step.title}”正在执行。"
                if status == "RUNNING"
                else f"补充步骤“{step.title}”未完成。"
            ),
        }, entity_type="step", entity_id=step.id)
        db.commit()
        return step.id
    finally:
        db.close()


def record_artifact(
    run_id: str | None,
    tenant_id: str,
    username: str,
    *,
    title: str,
    data: list | None,
    artifact_type: str = "table",
    source_snapshot: dict | None = None,
    query_sql: str | None = None,
    step_logical_key: str | None = None,
    is_truncated: bool = False,
) -> dict | None:
    """Persist an immutable result and return a bounded public reference."""
    if not run_id or not isinstance(data, list):
        return None
    db, run = _with_run(run_id, tenant_id, username)
    if not run or run.status in {"INTERRUPTING", "INTERRUPTED", "CANCELLING", "CANCELLED"}:
        if db:
            db.close()
        return None
    try:
        canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
        content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        step = db.query(AnalysisStep).filter(
            AnalysisStep.run_id == run.id,
            AnalysisStep.logical_key == step_logical_key,
        ).first() if step_logical_key else None
        existing = db.query(ResultArtifact).filter(
            ResultArtifact.run_id == run.id,
            ResultArtifact.content_hash == content_hash,
            ResultArtifact.artifact_type == artifact_type,
            ResultArtifact.step_id == (step.id if step else None),
        ).first()
        if existing:
            artifact = existing
            if step and not artifact.step_id:
                artifact.step_id = step.id
            if query_sql and not artifact.query_sql:
                artifact.query_sql = query_sql
                artifact.query_hash = hashlib.sha256(query_sql.encode("utf-8")).hexdigest()
        else:
            latest_artifact = None
            if step:
                latest_artifact = db.query(ResultArtifact).filter(
                    ResultArtifact.step_id == step.id,
                ).order_by(ResultArtifact.version.desc()).first()
            next_version = int(latest_artifact.version or 0) + 1 if latest_artifact else 1
            first_row = data[0] if data and isinstance(data[0], dict) else {}
            schema = [{
                "field_id": str(key),
                "label": str(key),
                "logical_type": _logical_type(value),
            } for key, value in first_row.items()]
            profile = profile_artifact_rows(data, schema, bool(is_truncated))
            artifact = ResultArtifact(
                id=new_id("art"),
                run_id=run.id,
                step_id=step.id if step else None,
                tenant_id=tenant_id,
                username=username,
                db_name=run.db_name,
                artifact_type=artifact_type,
                version=next_version,
                supersedes_artifact_id=latest_artifact.id if latest_artifact else None,
                schema_json=schema,
                data_json=data,
                preview_json=data[:20],
                profile_json=profile,
                row_count=len(data),
                column_count=len(schema),
                is_truncated=bool(is_truncated),
                storage_kind="inline_json",
                content_hash=content_hash,
                query_hash=hashlib.sha256((query_sql or "").encode("utf-8")).hexdigest() if query_sql else "",
                query_sql=query_sql,
                source_snapshot={"title": title, **(source_snapshot or {})},
                expires_at=datetime.datetime.utcnow() + datetime.timedelta(
                    days=max(1, int((run.policy_snapshot or {}).get("artifact_retention_days", 30)))
                ),
            )
            db.add(artifact)
            db.flush()
            if run.first_artifact_at is None:
                run.first_artifact_at = datetime.datetime.utcnow()
                if run.created_at:
                    observe(
                        "analysis_time_to_first_artifact_seconds",
                        (run.first_artifact_at - run.created_at).total_seconds(),
                    )
            append_event(db, run, "artifact.ready", {
                "artifact": {
                    "id": artifact.id,
                    "artifact_type": artifact.artifact_type,
                    "title": title,
                    "version": artifact.version,
                    "schema": artifact.schema_json,
                    "preview": artifact.preview_json,
                    "row_count": artifact.row_count,
                    "column_count": artifact.column_count,
                    "is_truncated": artifact.is_truncated,
                },
                "message": f"数据“{title}”已就绪，共 {len(data)} 条。",
            }, entity_type="artifact", entity_id=artifact.id)
            append_event(db, run, "analysis.adaptive_decision", {
                "artifact_id": artifact.id,
                **recommend_next_action(profile),
            }, entity_type="artifact", entity_id=artifact.id)
        db.commit()
        return {
            "id": artifact.id,
            "title": title,
            "artifact_type": artifact.artifact_type,
            "version": artifact.version,
            "preview": artifact.preview_json or [],
            "row_count": artifact.row_count,
            "is_truncated": artifact.is_truncated,
            "profile": artifact.profile_json or {},
        }
    finally:
        db.close()


def complete_run(run_id: str | None, tenant_id: str, username: str, message: str) -> None:
    db, run = _with_run(run_id, tenant_id, username)
    if not run or run.status in TERMINAL_RUN_STATUSES:
        if db:
            db.close()
        return
    try:
        # Compatibility bridge only: the dedicated orchestrator will own exact
        # transitions once /api/ask is fully replaced.
        run.status = "COMPLETED"
        run.finished_at = datetime.datetime.utcnow()
        if run.started_at is None:
            run.started_at = run.created_at
        if run.started_at:
            observe("analysis_run_duration_seconds", (run.finished_at - run.started_at).total_seconds())
        increment("analysis_runs_completed_total")
        append_event(db, run, "run.completed", {"status": "COMPLETED", "message": message})
        db.commit()
        clear_execution_scope(run.id)
    finally:
        db.close()
