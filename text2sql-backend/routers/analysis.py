"""Durable analysis-run APIs with replayable user-facing events."""

from __future__ import annotations

import asyncio
import concurrent.futures
import datetime
import hashlib
import json
import math
import re

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from core.config import get_effective_tenant_settings
from core.db import SessionLocal, get_db
from core.models import (
    AnalysisRun, AnalysisSource, AnalysisStep, AnalysisTemplate,
    AnalysisTemplateVersion, InsightReport, ResultArtifact, Tenant,
)
from core.security import get_current_user
from core.state import app_state
from repositories.analysis import append_event, build_run_snapshot, create_run, get_owned_run, list_events, new_id
from schemas.analysis import (
    AnalysisRunCreatedResponse,
    CreateAnalysisRunRequest,
    CreateAnalysisTemplateRequest,
    CreateFilteredViewRequest,
    InterruptAnalysisRunRequest,
    RunAnalysisTemplateRequest,
    RetryAnalysisStepRequest,
    ResumeAnalysisRunRequest,
)
from services.analysis.filter_service import (
    InvalidArtifactFilter,
    apply_view_filters,
    build_filter_schema,
    build_filtered_query,
    filterable_schema,
)
from services.analysis.artifact_profiler import profile_artifact_rows, recommend_next_action
from services.analysis.telemetry import increment
from services.analysis.recompute import create_downstream_recompute_branch
from services.analysis.legacy_bridge import is_run_interrupted
from services.analysis.template_governance import (
    TemplateGovernanceError,
    archive_template,
    list_template_versions,
    publish_template_version,
)
from services.analysis.state_machine import TERMINAL_RUN_STATUSES, InvalidRunTransition, transition_run
from services.sql_execution import (
    ExecutionCancelledError,
    cancel_execution_scope,
    clear_execution_scope,
    execute_sql_with_timeout,
)


router = APIRouter()
FILTER_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=6)


def _identity(current_user: dict) -> tuple[str, str]:
    tenant_id = current_user.get("tenant_id")
    username = current_user.get("username") or current_user.get("sub")
    if not tenant_id or not username:
        raise HTTPException(status_code=401, detail="登录身份缺少租户或用户信息")
    return str(tenant_id), str(username)


def _can_view_physical_schema(settings: dict, current_user: dict) -> bool:
    policies = settings.get("rbac_policies", {}).get(current_user.get("role", ""), [])
    return "view_physical_schema" in policies or "view_sql" in policies


def _role_policies(settings: dict, current_user: dict) -> set[str]:
    return set(settings.get("rbac_policies", {}).get(current_user.get("role", ""), []))


def _template_safe_title(value: str) -> str:
    text_value = re.sub(r"[\w.+-]+@[\w.-]+", "{敏感参数}", str(value or "分析步骤"))
    text_value = re.sub(r"(?<!\w)\d[\d./:-]*(?!\w)", "{参数}", text_value)
    return text_value[:300]


def _serialize_event(event) -> dict:
    return {
        "schema_version": 1,
        "run_id": event.run_id,
        "seq": event.seq,
        "occurred_at": event.created_at.isoformat() + "Z" if event.created_at else None,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "data": event.payload or {},
    }


@router.post("/api/analysis-runs", response_model=AnalysisRunCreatedResponse, status_code=202)
def create_analysis_run(
    request: CreateAnalysisRunRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a durable run and immediately expose an event URL to the UI."""
    tenant_id, username = _identity(current_user)
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    if not settings.get("analysis_run_enabled", False):
        raise HTTPException(status_code=409, detail="可追溯分析链路尚未对当前租户开启，已回退兼容问答链路")
    policy_snapshot = {
        "max_sql_steps": int(settings.get("analysis_max_sql_steps", 8)),
        "max_replan_rounds": int(settings.get("analysis_max_replan_rounds", 2)),
        "max_parallel_sql": int(settings.get("analysis_max_parallel_sql", 3)),
        "max_runtime_sec": int(settings.get("analysis_max_runtime_sec", 120)),
        "max_limit": int(settings.get("max_limit", 500)),
        "auto_reasoning": bool(settings.get("analysis_auto_reasoning", True)),
        "artifact_retention_days": int(settings.get("analysis_artifact_retention_days", 30)),
    }
    if request.idempotency_key:
        existing = db.query(AnalysisRun).filter(
            AnalysisRun.tenant_id == tenant_id,
            AnalysisRun.username == username,
            AnalysisRun.idempotency_key == request.idempotency_key,
        ).first()
        if existing:
            return AnalysisRunCreatedResponse(
                run_id=existing.id,
                status=existing.status,
                events_url=f"/api/analysis-runs/{existing.id}/events",
                snapshot_url=f"/api/analysis-runs/{existing.id}",
            )
    run = create_run(
        db,
        tenant_id=tenant_id,
        username=username,
        session_id=request.session_id,
        db_name=request.db_id,
        question=request.question.strip(),
        trigger_mode=request.reasoning_mode,
        policy_snapshot=policy_snapshot,
        context_snapshot={"history_refs": request.history_refs},
        template_version_id=request.template_version_id,
        idempotency_key=request.idempotency_key,
    )
    append_event(db, run, "run.created", {
        "status": run.status,
        "message": "分析任务已创建，正在识别相关数据来源…",
    })
    clear_execution_scope(run.id)
    db.commit()
    increment("analysis_runs_created_total")
    return AnalysisRunCreatedResponse(
        run_id=run.id,
        status=run.status,
        events_url=f"/api/analysis-runs/{run.id}/events",
        snapshot_url=f"/api/analysis-runs/{run.id}",
    )


@router.get("/api/analysis-runs")
def list_analysis_runs(
    session_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    query = db.query(AnalysisRun).filter(
        AnalysisRun.tenant_id == tenant_id,
        AnalysisRun.username == username,
    )
    if session_id is not None:
        query = query.filter(AnalysisRun.session_id == session_id)
    if status:
        query = query.filter(AnalysisRun.status == status)
    runs = query.order_by(AnalysisRun.created_at.desc()).limit(limit).all()
    return [{
        "run_id": item.id,
        "session_id": item.session_id,
        "question": item.question,
        "status": item.status,
        "mode": item.mode,
        "parent_run_id": item.parent_run_id,
        "event_seq": item.event_seq,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    } for item in runs]


@router.get("/api/analysis-runs/{run_id}")
def get_analysis_run(
    run_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    run = get_owned_run(db, run_id, tenant_id, username)
    if not run:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    return build_run_snapshot(db, run, _can_view_physical_schema(settings, current_user))


@router.get("/api/analysis-capabilities")
def get_analysis_capabilities(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, _ = _identity(current_user)
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    return {
        "analysis_run_enabled": bool(settings.get("analysis_run_enabled", False)),
        "auto_reasoning": bool(settings.get("analysis_auto_reasoning", True)),
        "adaptive_followup": bool(settings.get("analysis_adaptive_followup_enabled", True)),
        "result_followup": bool(settings.get("analysis_result_followup_enabled", True)),
        "auto_report": bool(settings.get("analysis_auto_report_enabled", True)),
        "templates": bool(settings.get("analysis_templates_enabled", True)),
        "legacy_fallback": True,
    }


def _get_owned_artifact(db: Session, artifact_id: str, tenant_id: str, username: str) -> ResultArtifact | None:
    return db.query(ResultArtifact).filter(
        ResultArtifact.id == artifact_id,
        ResultArtifact.tenant_id == tenant_id,
        ResultArtifact.username == username,
    ).first()


@router.get("/api/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    artifact = _get_owned_artifact(db, artifact_id, tenant_id, username)
    if not artifact:
        raise HTTPException(status_code=404, detail="数据结果不存在")
    return {
        "id": artifact.id,
        "run_id": artifact.run_id,
        "step_id": artifact.step_id,
        "artifact_type": artifact.artifact_type,
        "version": artifact.version,
        "schema": artifact.schema_json or [],
        "preview": artifact.preview_json or [],
        "profile": artifact.profile_json or {},
        "row_count": artifact.row_count,
        "column_count": artifact.column_count,
        "is_truncated": artifact.is_truncated,
        "source": artifact.source_snapshot or {},
        "created_at": artifact.created_at,
    }


@router.get("/api/artifacts/{artifact_id}/rows")
def get_artifact_rows(
    artifact_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    artifact = _get_owned_artifact(db, artifact_id, tenant_id, username)
    if not artifact:
        raise HTTPException(status_code=404, detail="数据结果不存在")
    rows = artifact.data_json or []
    page = rows[offset:offset + limit]
    next_offset = offset + len(page)
    return {
        "artifact_id": artifact.id,
        "rows": page,
        "offset": offset,
        "limit": limit,
        "total": len(rows),
        "next_offset": next_offset if next_offset < len(rows) else None,
    }


@router.get("/api/reports/{report_id}/evidence")
def get_report_evidence(
    report_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    report = db.query(InsightReport).filter(InsightReport.id == report_id).first()
    if not report:
        raise HTTPException(status_code=404, detail="分析报告不存在")
    run = get_owned_run(db, report.run_id, tenant_id, username)
    if not run:
        raise HTTPException(status_code=404, detail="分析报告不存在")
    return {
        "report_id": report.id,
        "verification": report.verification or {},
        "claims": report.claims or [],
        "artifact_ids": report.artifact_ids or [],
    }


@router.get("/api/artifacts/{artifact_id}/filter-schema")
def get_artifact_filter_schema(
    artifact_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    artifact = _get_owned_artifact(db, artifact_id, tenant_id, username)
    if not artifact:
        raise HTTPException(status_code=404, detail="数据结果不存在")
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    policies = _role_policies(settings, current_user)
    allow_sensitive = current_user.get("role") == "admin" or "filter_sensitive_fields" in policies
    return {"artifact_id": artifact.id, **build_filter_schema(
        artifact.schema_json or [], allow_sensitive=allow_sensitive,
    )}


@router.get("/api/artifacts/{artifact_id}/filter-options")
def get_artifact_filter_options(
    artifact_id: str,
    field_id: str = Query(min_length=1, max_length=200),
    search: str = Query(default="", max_length=100),
    offset: int = Query(default=0, ge=0, le=10000),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return bounded values from the immutable artifact, never from a raw table."""
    tenant_id, username = _identity(current_user)
    artifact = _get_owned_artifact(db, artifact_id, tenant_id, username)
    if not artifact:
        raise HTTPException(status_code=404, detail="数据结果不存在")
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    policies = _role_policies(settings, current_user)
    allowed_schema = filterable_schema(
        artifact.schema_json or [],
        allow_sensitive=current_user.get("role") == "admin" or "filter_sensitive_fields" in policies,
    )
    schema_fields = {str(item.get("field_id")) for item in allowed_schema}
    if field_id not in schema_fields:
        raise HTTPException(status_code=400, detail="该字段不可用于过滤")
    needle = search.casefold().strip()
    values = []
    seen = set()
    for row in artifact.data_json or []:
        value = row.get(field_id) if isinstance(row, dict) else None
        key = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen or (needle and needle not in str(value).casefold()):
            continue
        seen.add(key)
        values.append(value)
        if len(values) >= offset + limit + 1:
            break
    page = values[offset:offset + limit]
    has_more = len(values) > offset + limit
    return {
        "artifact_id": artifact.id,
        "field_id": field_id,
        "options": page,
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": offset + len(page) if has_more else None,
    }


def _json_safe_rows(dataframe) -> list[dict]:
    rows = dataframe.to_dict(orient="records") if dataframe is not None else []
    for row in rows:
        for key, value in list(row.items()):
            if value is None:
                continue
            try:
                if isinstance(value, float) and math.isnan(value):
                    row[key] = None
                elif hasattr(value, "isoformat"):
                    row[key] = value.isoformat()
                elif hasattr(value, "item"):
                    row[key] = value.item()
            except (TypeError, ValueError):
                row[key] = str(value)
    return rows


def _mark_downstream_stale(db: Session, run: AnalysisRun, upstream_step_id: str | None) -> list[dict]:
    if not upstream_step_id:
        return []
    steps = db.query(AnalysisStep).filter(AnalysisStep.run_id == run.id).all()
    impacted_ids = {upstream_step_id}
    impacted = []
    changed = True
    while changed:
        changed = False
        for step in steps:
            if step.id in impacted_ids:
                continue
            if any(dependency in impacted_ids for dependency in (step.dependencies or [])):
                impacted_ids.add(step.id)
                impacted.append(step)
                changed = True
    for step in impacted:
        if step.status in {"COMPLETED", "READY", "BLOCKED"}:
            step.status = "STALE"
            step.safe_error_message = "上游结果已应用新筛选条件，需要基于新版本重新计算。"
    return [{"step_id": step.id, "title": step.title, "status": step.status} for step in impacted]


def _recompute_response(db, run, artifact, filters, downstream_impact, request):
    if not request.recompute_downstream or not downstream_impact:
        return None
    child = create_downstream_recompute_branch(
        db,
        parent=run,
        filtered_artifact=artifact,
        filters=filters,
        impacted_step_ids=[item["step_id"] for item in downstream_impact],
        idempotency_key=request.idempotency_key,
    )
    return {
        "run_id": child.id,
        "status": child.status,
        "question": child.question,
        "parent_run_id": run.id,
    }


@router.post("/api/artifacts/{artifact_id}/filtered-views")
def create_filtered_view(
    artifact_id: str,
    request: CreateFilteredViewRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Filter current rows instantly or replay the original read-only query."""
    tenant_id, username = _identity(current_user)
    artifact = _get_owned_artifact(db, artifact_id, tenant_id, username)
    if not artifact:
        raise HTTPException(status_code=404, detail="数据结果不存在")
    run = get_owned_run(db, artifact.run_id, tenant_id, username)
    if not run:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    filters = [item.model_dump() for item in request.filters]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    policies = _role_policies(settings, current_user)
    allowed_filter_schema = filterable_schema(
        artifact.schema_json or [],
        allow_sensitive=current_user.get("role") == "admin" or "filter_sensitive_fields" in policies,
    )

    try:
        if request.mode == "view":
            rows = apply_view_filters(
                artifact.data_json or [], filters, allowed_filter_schema,
                int(settings.get("analysis_filter_max_date_range_days", 3660)),
            )
            return {
                "mode": "view",
                "artifact_id": artifact.id,
                "rows": rows,
                "row_count": len(rows),
                "source_row_count": len(artifact.data_json or []),
                "message": f"视图筛选完成，当前显示 {len(rows)} 条结果。",
            }

        if not artifact.query_sql:
            raise HTTPException(status_code=409, detail="该结果未保存可重放查询，请使用“当前结果筛选”")
        if run.status in {"INTERRUPTING", "INTERRUPTED", "CANCELLING", "CANCELLED"}:
            raise HTTPException(status_code=409, detail="分析已中断，不能重新执行查询；仍可筛选已完成结果")
        active_db_name = app_state.active_db_names.get(tenant_id)
        if not active_db_name or tenant_id not in app_state.vn_instances:
            raise HTTPException(status_code=409, detail="原数据源当前未连接，请先恢复连接后再重新查询")
        if run.db_name and active_db_name != run.db_name:
            raise HTTPException(status_code=409, detail="当前数据源与生成该结果时不同，请切回原数据源后再重新查询")

        dialect = app_state.active_db_types.get(tenant_id) or "sqlite"
        max_limit = int(settings.get("max_limit", 500))
        filtered_sql = build_filtered_query(
            artifact.query_sql,
            filters,
            allowed_filter_schema,
            dialect,
            max_limit,
            int(settings.get("analysis_filter_max_date_range_days", 3660)),
        )
        append_event(db, run, "artifact.filter_started", {
            "artifact_id": artifact.id,
            "mode": "rerun",
            "message": "筛选条件已校验，正在重新查询数据…",
        }, entity_type="artifact", entity_id=artifact.id)
        db.commit()

        try:
            dataframe = execute_sql_with_timeout(
                app_state.get_vn(tenant_id),
                filtered_sql,
                float(settings.get("timeout", 30)),
                FILTER_EXECUTOR,
                cancellation_scope=run.id,
                cancellation_probe=lambda: is_run_interrupted(run.id, tenant_id, username),
            )
            rows = _json_safe_rows(dataframe)
        except ExecutionCancelledError as exc:
            raise HTTPException(status_code=409, detail="重新查询已被用户中断") from exc
        except concurrent.futures.TimeoutError as exc:
            raise HTTPException(status_code=504, detail="重新查询超时，可减少筛选范围后重试") from exc
        except Exception as exc:
            append_event(db, run, "artifact.filter_failed", {
                "artifact_id": artifact.id,
                "message": "重新查询未完成，原结果未受影响。",
            }, entity_type="artifact", entity_id=artifact.id)
            db.commit()
            raise HTTPException(status_code=502, detail="重新查询未完成，原结果未受影响；请调整筛选条件后重试") from exc

        canonical = json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str)
        content_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        query_hash = hashlib.sha256(filtered_sql.encode("utf-8")).hexdigest()
        existing_filtered = db.query(ResultArtifact).filter(
            ResultArtifact.run_id == run.id,
            ResultArtifact.parent_artifact_id == artifact.id,
            ResultArtifact.content_hash == content_hash,
            ResultArtifact.query_hash == query_hash,
        ).first()
        if existing_filtered:
            downstream_impact = _mark_downstream_stale(db, run, existing_filtered.step_id)
            recompute_run = _recompute_response(
                db, run, existing_filtered, filters, downstream_impact, request
            )
            db.commit()
            return {
                "mode": "rerun", "artifact_id": existing_filtered.id,
                "parent_artifact_id": artifact.id, "version": existing_filtered.version,
                "rows": existing_filtered.data_json or [], "row_count": existing_filtered.row_count,
                "schema": existing_filtered.schema_json or [],
                "recompute_downstream": "branched" if recompute_run else "not_requested",
                "downstream_impact": downstream_impact,
                "recompute_run": recompute_run,
                "message": f"相同筛选结果已存在，已恢复 {existing_filtered.row_count} 条结果。",
            }
        latest_version = db.query(func.max(ResultArtifact.version)).filter(
            ResultArtifact.step_id == artifact.step_id
        ).scalar() if artifact.step_id else artifact.version
        new_artifact = ResultArtifact(
            id=new_id("art"),
            run_id=run.id,
            step_id=artifact.step_id,
            tenant_id=tenant_id,
            username=username,
            db_name=artifact.db_name,
            artifact_type=artifact.artifact_type,
            version=int(latest_version or artifact.version or 1) + 1,
            supersedes_artifact_id=artifact.id,
            parent_artifact_id=artifact.id,
            schema_json=artifact.schema_json or [],
            data_json=rows,
            preview_json=rows[:20],
            profile_json=profile_artifact_rows(rows, artifact.schema_json or [], len(rows) >= max_limit),
            filter_spec=filters,
            row_count=len(rows),
            column_count=len(artifact.schema_json or []),
            is_truncated=len(rows) >= max_limit,
            storage_kind="inline_json",
            content_hash=content_hash,
            query_hash=query_hash,
            query_sql=filtered_sql,
            source_snapshot={
                **(artifact.source_snapshot or {}),
                "filtered_from_artifact_id": artifact.id,
                "active_db_name": active_db_name,
            },
        )
        db.add(new_artifact)
        db.flush()
        downstream_impact = _mark_downstream_stale(db, run, artifact.step_id)
        append_event(db, run, "artifact.filter_applied", {
            "artifact_id": new_artifact.id,
            "parent_artifact_id": artifact.id,
            "version": new_artifact.version,
            "row_count": len(rows),
            "message": f"重新查询完成，得到 {len(rows)} 条结果。",
        }, entity_type="artifact", entity_id=new_artifact.id)
        append_event(db, run, "analysis.adaptive_decision", {
            "artifact_id": new_artifact.id,
            **recommend_next_action(new_artifact.profile_json or {}),
        }, entity_type="artifact", entity_id=new_artifact.id)
        if downstream_impact:
            append_event(db, run, "steps.stale", {
                "upstream_artifact_id": new_artifact.id,
                "steps": downstream_impact,
                "message": f"新筛选影响 {len(downstream_impact)} 个下游步骤，已标记为需要重算。",
            }, entity_type="step")
        recompute_run = _recompute_response(db, run, new_artifact, filters, downstream_impact, request)
        db.commit()
        increment("analysis_filters_applied_total")
        return {
            "mode": "rerun",
            "artifact_id": new_artifact.id,
            "parent_artifact_id": artifact.id,
            "version": new_artifact.version,
            "rows": rows,
            "row_count": len(rows),
            "schema": new_artifact.schema_json,
            "recompute_downstream": "branched" if recompute_run else "not_requested",
            "recompute_run": recompute_run,
            "downstream_impact": downstream_impact,
            "message": f"重新查询完成，得到 {len(rows)} 条结果。",
        }
    except InvalidArtifactFilter as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/analysis-runs/{run_id}/events")
def stream_analysis_events(
    run_id: str,
    after_seq: int = Query(default=0, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Replay missed events, then stream new persisted events and heartbeats."""
    tenant_id, username = _identity(current_user)
    if not get_owned_run(db, run_id, tenant_id, username):
        raise HTTPException(status_code=404, detail="分析任务不存在")
    try:
        cursor = max(after_seq, int(last_event_id or 0))
    except ValueError:
        cursor = after_seq

    async def event_stream():
        nonlocal cursor
        last_heartbeat = datetime.datetime.utcnow()
        while True:
            stream_db = SessionLocal()
            try:
                run = get_owned_run(stream_db, run_id, tenant_id, username)
                if not run:
                    return
                events = list_events(stream_db, run_id, cursor)
                terminal = run.status in TERMINAL_RUN_STATUSES
            finally:
                stream_db.close()

            for event in events:
                cursor = event.seq
                payload = json.dumps(_serialize_event(event), ensure_ascii=False, default=str)
                yield f"id: {event.seq}\nevent: {event.event_type}\ndata: {payload}\n\n"
                last_heartbeat = datetime.datetime.utcnow()

            if terminal and not events:
                return
            now = datetime.datetime.utcnow()
            if (now - last_heartbeat).total_seconds() >= 10:
                heartbeat = json.dumps({
                    "schema_version": 1,
                    "run_id": run_id,
                    "seq": cursor,
                    "occurred_at": now.isoformat() + "Z",
                    "data": {"message": "分析仍在进行"},
                }, ensure_ascii=False)
                yield f"event: heartbeat\ndata: {heartbeat}\n\n"
                last_heartbeat = now
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/analysis-runs/{run_id}/interrupt")
def interrupt_analysis_run(
    run_id: str,
    request: InterruptAnalysisRunRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Stop future work while preserving artifacts that already completed."""
    tenant_id, username = _identity(current_user)
    run = get_owned_run(db, run_id, tenant_id, username)
    if not run:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    if run.status == "INTERRUPTED":
        return {"run_id": run.id, "status": run.status, "message": "后续分析已经中断"}
    if run.status in TERMINAL_RUN_STATUSES:
        raise HTTPException(status_code=409, detail=f"当前任务状态为 {run.status}，无法中断")

    try:
        transition_run(run, "INTERRUPTING")
    except InvalidRunTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    append_event(db, run, "run.interrupting", {
        "status": run.status,
        "message": "已收到中断请求，正在停止后续查询；已完成结果会保留。",
        "reason": request.reason[:500],
    })
    if request.rejected_source_ids:
        sources = db.query(AnalysisSource).filter(
            AnalysisSource.run_id == run.id,
            AnalysisSource.id.in_(request.rejected_source_ids),
        ).all()
        for source in sources:
            source.status = "rejected_by_user"
        append_event(db, run, "sources.rejected", {
            "source_ids": [source.id for source in sources],
        }, entity_type="source")

    cancelled_steps = db.query(AnalysisStep).filter(
        AnalysisStep.run_id == run.id,
        AnalysisStep.status.in_(["PENDING", "READY", "BLOCKED"]),
    ).all()
    cancelled_at = datetime.datetime.utcnow()
    for step in cancelled_steps:
        step.status = "CANCELLED_BY_USER"
        step.finished_at = cancelled_at
        step.safe_error_message = "用户已中断后续分析，该步骤未执行。"
        append_event(db, run, "step.cancelled_by_user", {
            "step_id": step.id,
            "logical_key": step.logical_key,
            "status": step.status,
            "message": f"步骤“{step.title}”已因用户中断而取消。",
        }, entity_type="step", entity_id=step.id)

    cancelled_execution_count = cancel_execution_scope(run.id)
    transition_run(run, "INTERRUPTED")
    append_event(db, run, "run.interrupted", {
        "status": run.status,
        "message": "后续分析已中断，已完成结果仍可查看。",
        "cancelled_execution_count": cancelled_execution_count,
    })
    db.commit()
    increment("analysis_runs_interrupted_total")
    return {
        "run_id": run.id,
        "status": run.status,
        "cancelled_execution_count": cancelled_execution_count,
        "cancelled_step_count": len(cancelled_steps),
        "cancelled_step_ids": [step.id for step in cancelled_steps],
        "message": "后续分析已中断，已完成结果仍可查看。",
    }


@router.post("/api/analysis-runs/{run_id}/steps/{step_id}/retry", status_code=202)
def retry_analysis_step(
    run_id: str,
    step_id: str,
    request: RetryAnalysisStepRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create an isolated child run; never overwrite the original evidence chain."""
    tenant_id, username = _identity(current_user)
    parent = get_owned_run(db, run_id, tenant_id, username)
    if not parent:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    step = db.query(AnalysisStep).filter(
        AnalysisStep.id == step_id,
        AnalysisStep.run_id == parent.id,
    ).first()
    if not step:
        raise HTTPException(status_code=404, detail="分析步骤不存在")
    if step.status not in {"FAILED", "STALE"}:
        raise HTTPException(status_code=409, detail="只有失败或受上游版本影响的步骤可以单独重试")
    if request.idempotency_key:
        existing = db.query(AnalysisRun).filter(
            AnalysisRun.tenant_id == tenant_id,
            AnalysisRun.username == username,
            AnalysisRun.idempotency_key == request.idempotency_key,
        ).first()
        if existing:
            return {
                "run_id": existing.id, "status": existing.status,
                "question": existing.question,
                "message": "已恢复此前创建的步骤重试任务。",
            }
    retry_question = (step.question or parent.question).strip()
    child = create_run(
        db, tenant_id=tenant_id, username=username,
        session_id=parent.session_id, db_name=parent.db_name,
        question=retry_question, trigger_mode="step_retry",
        policy_snapshot={**(parent.policy_snapshot or {}), "retry_step_id": step.id},
        context_snapshot={
            "parent_run_id": parent.id,
            "retry_step_id": step.id,
            "retry_reason": request.reason,
        },
        idempotency_key=request.idempotency_key,
    )
    child.parent_run_id = parent.id
    child.root_run_id = parent.root_run_id or parent.id
    child.mode = "retry"
    append_event(db, child, "run.created_for_step_retry", {
        "parent_run_id": parent.id, "source_step_id": step.id,
        "message": f"已为步骤“{step.title}”创建独立重试任务。",
    })
    append_event(db, parent, "step.retry_branched", {
        "step_id": step.id, "child_run_id": child.id,
        "message": f"步骤“{step.title}”将在独立分支中重试，原结果保持不变。",
    }, entity_type="step", entity_id=step.id)
    step.attempt = int(step.attempt or 1) + 1
    db.commit()
    return {
        "run_id": child.id, "status": child.status,
        "question": retry_question,
        "message": "已创建独立重试分支，正在重新执行该步骤。",
    }


@router.post("/api/analysis-runs/{run_id}/steps/{step_id}/skip")
def skip_analysis_step(
    run_id: str,
    step_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Explicitly close a failed/stale branch without changing its evidence."""
    tenant_id, username = _identity(current_user)
    run = get_owned_run(db, run_id, tenant_id, username)
    if not run:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    step = db.query(AnalysisStep).filter(
        AnalysisStep.id == step_id,
        AnalysisStep.run_id == run.id,
    ).first()
    if not step:
        raise HTTPException(status_code=404, detail="分析步骤不存在")
    if step.status == "SKIPPED":
        return {"run_id": run.id, "step_id": step.id, "status": step.status, "message": "该步骤已跳过。"}
    if step.status not in {"FAILED", "STALE"}:
        raise HTTPException(status_code=409, detail="只能跳过失败或已失效的步骤")
    step.status = "SKIPPED"
    step.finished_at = datetime.datetime.utcnow()
    step.updated_at = step.finished_at
    append_event(db, run, "step.skipped", {
        "step_id": step.id,
        "status": "SKIPPED",
        "message": f"已跳过步骤“{step.title}”，已完成的其他结果保持不变。",
    }, entity_type="step", entity_id=step.id)
    db.commit()
    return {
        "run_id": run.id, "step_id": step.id, "status": step.status,
        "message": "已跳过该步骤，其他已完成结果不受影响。",
    }


@router.post("/api/analysis-runs/{run_id}/resume", status_code=202)
def resume_analysis_run(
    run_id: str,
    request: ResumeAnalysisRunRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    parent = get_owned_run(db, run_id, tenant_id, username)
    if not parent:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    if parent.status != "RECOVERY_REQUIRED":
        raise HTTPException(status_code=409, detail="当前任务不需要恢复")
    if request.idempotency_key:
        existing = db.query(AnalysisRun).filter(
            AnalysisRun.tenant_id == tenant_id,
            AnalysisRun.username == username,
            AnalysisRun.idempotency_key == request.idempotency_key,
        ).first()
        if existing:
            return {"run_id": existing.id, "question": existing.question, "status": existing.status}
    completed_artifact_ids = [item[0] for item in db.query(ResultArtifact.id).filter(
        ResultArtifact.run_id == parent.id,
    ).order_by(ResultArtifact.created_at.asc()).all()]
    child = create_run(
        db, tenant_id=tenant_id, username=username,
        session_id=parent.session_id, db_name=parent.db_name,
        question=parent.question, trigger_mode="resume",
        policy_snapshot={**(parent.policy_snapshot or {}), "resumed_from": parent.id},
        context_snapshot={
            **(parent.context_snapshot or {}),
            "resumed_from": parent.id,
            "resume_reason": request.reason,
            "completed_artifact_ids": completed_artifact_ids,
        },
        template_version_id=parent.template_version_id,
        idempotency_key=request.idempotency_key,
    )
    child.parent_run_id = parent.id
    child.root_run_id = parent.root_run_id or parent.id
    child.mode = "resume"
    append_event(db, child, "run.resumed_as_child", {
        "parent_run_id": parent.id,
        "completed_artifact_ids": completed_artifact_ids,
        "message": "已创建恢复分支；原任务和已完成结果保持只读。",
    })
    append_event(db, parent, "run.resume_branched", {
        "child_run_id": child.id,
        "message": "已从中断点创建恢复分支。",
    })
    db.commit()
    return {
        "run_id": child.id, "question": child.question, "status": child.status,
        "message": "恢复分支已创建，正在重新执行未完成分析。",
    }


@router.post("/api/analysis-runs/{run_id}/templates", status_code=201)
def create_template_from_run(
    run_id: str,
    request: CreateAnalysisTemplateRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    run = get_owned_run(db, run_id, tenant_id, username)
    if not run:
        raise HTTPException(status_code=404, detail="分析任务不存在")
    if run.status != "COMPLETED":
        raise HTTPException(status_code=409, detail="只有已完成的分析才能保存为模板")
    if not db.query(ResultArtifact).filter(
        ResultArtifact.run_id == run.id,
        ResultArtifact.artifact_type != "source_preview",
    ).first():
        raise HTTPException(status_code=409, detail="当前分析没有可核验的数据结果，不能保存模板")
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    if not settings.get("analysis_templates_enabled", True):
        raise HTTPException(status_code=409, detail="分析模板功能尚未对当前租户开启")
    policies = _role_policies(settings, current_user)
    if request.scope == "tenant" and not ({"manage_asset", "publish_analysis_template"} & policies):
        raise HTTPException(status_code=403, detail="当前角色只能保存个人模板")

    steps = db.query(AnalysisStep).filter(AnalysisStep.run_id == run.id).order_by(
        AnalysisStep.created_at.asc()
    ).all()
    logical_by_id = {step.id: step.logical_key for step in steps}
    definition = {
        "schema_version": 1,
        "source_question": run.question,
        "steps": [{
            "logical_key": step.logical_key,
            "title": _template_safe_title(step.title),
            "step_type": step.step_type,
            "dependencies": [logical_by_id[item] for item in step.dependencies or [] if item in logical_by_id],
        } for step in steps],
        # Deliberately excludes SQL, result rows, physical source names and
        # concrete filter values. They are resolved again for every run.
    }
    template = AnalysisTemplate(
        id=new_id("tpl"), tenant_id=tenant_id, owner_username=username,
        name=request.name.strip(), description=request.description.strip(),
        scope=request.scope, status="draft", source_run_id=run.id, current_version=1,
    )
    db.add(template)
    db.flush()
    version = AnalysisTemplateVersion(
        id=new_id("tplv"), template_id=template.id, version=1,
        definition=definition,
        parameter_schema={
            "type": "object",
            "required": ["question"],
            "properties": {"question": {"type": "string", "title": "本次分析问题"}},
        },
        verification={"source_run_id": run.id, "artifact_grounded": True},
        created_by=username,
    )
    db.add(version)
    append_event(db, run, "template.drafted", {
        "template_id": template.id, "version": 1,
        "message": f"分析路径已保存为模板草稿“{template.name}”。",
    }, entity_type="template", entity_id=template.id)
    db.commit()
    return {"id": template.id, "name": template.name, "scope": template.scope, "status": template.status, "version": 1}


@router.get("/api/analysis-templates")
def list_analysis_templates(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    templates = db.query(AnalysisTemplate).filter(
        AnalysisTemplate.tenant_id == tenant_id,
        or_(
            AnalysisTemplate.owner_username == username,
            and_(AnalysisTemplate.scope == "tenant", AnalysisTemplate.status == "published"),
        ),
        AnalysisTemplate.status != "archived",
    ).order_by(AnalysisTemplate.updated_at.desc()).all()
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    policies = _role_policies(settings, current_user)
    can_publish = bool({"manage_asset", "publish_analysis_template"} & policies)
    response = []
    for item in templates:
        version_ids = [row[0] for row in db.query(AnalysisTemplateVersion.id).filter(
            AnalysisTemplateVersion.template_id == item.id
        ).all()]
        status_counts = dict(db.query(AnalysisRun.status, func.count(AnalysisRun.id)).filter(
            AnalysisRun.template_version_id.in_(version_ids)
        ).group_by(AnalysisRun.status).all()) if version_ids else {}
        run_count = sum(status_counts.values())
        completed_count = sum(status_counts.get(status, 0) for status in ("COMPLETED", "COMPLETED_DATA_ONLY"))
        response.append({
            "id": item.id, "name": item.name, "description": item.description,
            "scope": item.scope, "status": item.status,
            "current_version": item.current_version, "owner_username": item.owner_username,
            "can_manage": item.owner_username == username or can_publish,
            "can_publish": can_publish,
            "metrics": {
                "run_count": run_count,
                "completed_count": completed_count,
                "completion_rate": round(completed_count / run_count, 4) if run_count else None,
            },
        })
    return response


@router.get("/api/analysis-templates/{template_id}/versions")
def list_analysis_template_versions(
    template_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    template = db.query(AnalysisTemplate).filter(
        AnalysisTemplate.id == template_id,
        AnalysisTemplate.tenant_id == tenant_id,
        or_(AnalysisTemplate.owner_username == username, AnalysisTemplate.status == "published"),
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="分析模板不存在")
    versions = list_template_versions(db, template.id)
    return [{
        "id": item.id,
        "version": item.version,
        "is_current": item.version == template.current_version,
        "parameter_schema": item.parameter_schema or {},
        "verification": item.verification or {},
        "created_by": item.created_by,
        "created_at": item.created_at,
    } for item in versions]


def _publish_template_version(db, template, version_number, current_user):
    tenant = db.query(Tenant).filter(Tenant.id == template.tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    policies = _role_policies(settings, current_user)
    if not ({"manage_asset", "publish_analysis_template"} & policies):
        raise HTTPException(status_code=403, detail="当前角色无权发布租户模板")
    try:
        version = publish_template_version(db, template, version_number)
    except TemplateGovernanceError as exc:
        status_code = 404 if str(exc) == "模板版本不存在" else 409
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    db.commit()
    return {"id": template.id, "status": template.status, "scope": template.scope, "version": version.version}


@router.post("/api/analysis-templates/{template_id}/publish")
def publish_analysis_template(
    template_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    template = db.query(AnalysisTemplate).filter(
        AnalysisTemplate.id == template_id,
        AnalysisTemplate.tenant_id == tenant_id,
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="分析模板不存在")
    return _publish_template_version(db, template, template.current_version, current_user)


@router.post("/api/analysis-templates/{template_id}/versions/{version}/publish")
def publish_specific_analysis_template_version(
    template_id: str,
    version: int,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, _ = _identity(current_user)
    template = db.query(AnalysisTemplate).filter(
        AnalysisTemplate.id == template_id,
        AnalysisTemplate.tenant_id == tenant_id,
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="分析模板不存在")
    return _publish_template_version(db, template, version, current_user)


@router.post("/api/analysis-templates/{template_id}/archive")
def archive_analysis_template(
    template_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    template = db.query(AnalysisTemplate).filter(
        AnalysisTemplate.id == template_id,
        AnalysisTemplate.tenant_id == tenant_id,
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="分析模板不存在")
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    policies = _role_policies(settings, current_user)
    if template.owner_username != username and not ({"manage_asset", "publish_analysis_template"} & policies):
        raise HTTPException(status_code=403, detail="当前角色无权归档该模板")
    archive_template(template)
    db.commit()
    return {"id": template.id, "status": template.status}


@router.post("/api/analysis-templates/{template_id}/runs", response_model=AnalysisRunCreatedResponse, status_code=202)
def run_analysis_template(
    template_id: str,
    request: RunAnalysisTemplateRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id, username = _identity(current_user)
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    if not settings.get("analysis_templates_enabled", True):
        raise HTTPException(status_code=409, detail="分析模板功能尚未对当前租户开启")
    template = db.query(AnalysisTemplate).filter(
        AnalysisTemplate.id == template_id,
        AnalysisTemplate.tenant_id == tenant_id,
        or_(AnalysisTemplate.status == "published", AnalysisTemplate.owner_username == username),
    ).first()
    if not template:
        raise HTTPException(status_code=404, detail="可用的分析模板不存在")
    version = db.query(AnalysisTemplateVersion).filter(
        AnalysisTemplateVersion.template_id == template.id,
        AnalysisTemplateVersion.version == template.current_version,
    ).first()
    if not version:
        raise HTTPException(status_code=409, detail="模板版本不可用")
    if request.idempotency_key:
        existing = db.query(AnalysisRun).filter(
            AnalysisRun.tenant_id == tenant_id,
            AnalysisRun.username == username,
            AnalysisRun.idempotency_key == request.idempotency_key,
        ).first()
        if existing:
            return AnalysisRunCreatedResponse(
                run_id=existing.id, status=existing.status,
                events_url=f"/api/analysis-runs/{existing.id}/events",
                snapshot_url=f"/api/analysis-runs/{existing.id}",
            )
    run = create_run(
        db, tenant_id=tenant_id, username=username,
        session_id=request.session_id, db_name=request.db_id,
        question=request.question.strip(), trigger_mode="template",
        policy_snapshot={"template_id": template.id, "template_version": version.version},
        context_snapshot={"template_parameters": request.parameters},
        template_version_id=version.id, idempotency_key=request.idempotency_key,
    )
    append_event(db, run, "run.created_from_template", {
        "template_id": template.id, "template_version": version.version,
        "message": f"已按模板“{template.name}”创建分析任务，正在重新识别数据来源。",
    })
    db.commit()
    return AnalysisRunCreatedResponse(
        run_id=run.id, status=run.status,
        events_url=f"/api/analysis-runs/{run.id}/events",
        snapshot_url=f"/api/analysis-runs/{run.id}",
    )
