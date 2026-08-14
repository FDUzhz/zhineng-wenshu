"""Tenant-scoped persistence operations for analysis runs."""

from __future__ import annotations

import datetime
import uuid

from sqlalchemy.orm import Session

from core.models import (
    AnalysisEvent,
    AnalysisRun,
    AnalysisSource,
    AnalysisStep,
    InsightReport,
    ResultArtifact,
)
from services.analysis.metadata_security import decrypt_physical_name


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def get_owned_run(db: Session, run_id: str, tenant_id: str, username: str) -> AnalysisRun | None:
    return db.query(AnalysisRun).filter(
        AnalysisRun.id == run_id,
        AnalysisRun.tenant_id == tenant_id,
        AnalysisRun.username == username,
    ).first()


def create_run(
    db: Session,
    *,
    tenant_id: str,
    username: str,
    session_id: str,
    db_name: str,
    question: str,
    trigger_mode: str,
    policy_snapshot: dict,
    context_snapshot: dict,
    template_version_id: str | None = None,
    idempotency_key: str | None = None,
) -> AnalysisRun:
    now = datetime.datetime.utcnow()
    run = AnalysisRun(
        id=new_id("run"),
        tenant_id=tenant_id,
        username=username,
        session_id=session_id,
        db_name=db_name,
        question=question,
        normalized_question=question,
        status="CREATED",
        trigger_mode=trigger_mode,
        policy_snapshot=policy_snapshot,
        context_snapshot=context_snapshot,
        template_version_id=template_version_id,
        idempotency_key=idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(run)
    db.flush()
    return run


def append_event(
    db: Session,
    run: AnalysisRun,
    event_type: str,
    payload: dict,
    *,
    entity_type: str = "run",
    entity_id: str | None = None,
) -> AnalysisEvent:
    # Atomic increment avoids duplicate SSE sequence numbers when source
    # previews and SQL subtasks finish concurrently in different sessions.
    now = datetime.datetime.utcnow()
    db.flush()
    db.query(AnalysisRun).filter(AnalysisRun.id == run.id).update({
        AnalysisRun.event_seq: AnalysisRun.event_seq + 1,
        AnalysisRun.updated_at: now,
    }, synchronize_session=False)
    db.flush()
    db.refresh(run, attribute_names=["event_seq", "updated_at"])
    event = AnalysisEvent(
        run_id=run.id,
        seq=run.event_seq,
        event_type=event_type,
        entity_type=entity_type,
        entity_id=entity_id,
        payload=payload,
    )
    db.add(event)
    db.flush()
    return event


def list_events(db: Session, run_id: str, after_seq: int = 0, limit: int = 200) -> list[AnalysisEvent]:
    return db.query(AnalysisEvent).filter(
        AnalysisEvent.run_id == run_id,
        AnalysisEvent.seq > max(0, after_seq),
    ).order_by(AnalysisEvent.seq.asc()).limit(min(max(limit, 1), 1000)).all()


def build_run_snapshot(
    db: Session,
    run: AnalysisRun,
    include_physical_names: bool = False,
    *,
    include_artifact_data: bool = False,
) -> dict:
    """Build a lightweight run snapshot.

    Full artifact rows are served by the paged artifact endpoint.  Keeping
    snapshots to metadata plus the bounded preview prevents refresh/reconnect
    from repeatedly transferring every result row.
    """
    sources = db.query(AnalysisSource).filter(AnalysisSource.run_id == run.id).order_by(
        AnalysisSource.discovered_at.asc()
    ).all()
    steps = db.query(AnalysisStep).filter(AnalysisStep.run_id == run.id).order_by(
        AnalysisStep.created_at.asc()
    ).all()
    artifacts = db.query(ResultArtifact).filter(ResultArtifact.run_id == run.id).order_by(
        ResultArtifact.created_at.asc()
    ).all()
    reports = db.query(InsightReport).filter(InsightReport.run_id == run.id).order_by(
        InsightReport.version.asc()
    ).all()
    trajectory_events = [event for event in list_events(db, run.id, limit=100)
                         if event.event_type == "agent_trajectory"]

    return {
        "id": run.id,
        "session_id": run.session_id,
        "db_name": run.db_name,
        "question": run.question,
        "status": run.status,
        "mode": run.mode,
        "plan_version": run.plan_version,
        "event_seq": run.event_seq,
        "parent_run_id": run.parent_run_id,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "events": [{
            "seq": event.seq,
            "event_type": event.event_type,
            "payload": event.payload or {},
        } for event in trajectory_events],
        "sources": [{
            "id": source.id,
            "display_name": source.display_name,
            "physical_name": decrypt_physical_name(source.physical_name_encrypted or source.physical_name) if include_physical_names else None,
            "source_type": source.source_type,
            "reason": source.reason,
            "matched_fields": source.matched_fields or [],
            "confidence": source.confidence,
            "usage": source.usage or {},
            "status": source.status,
            "preview_artifact_id": source.preview_artifact_id,
            "preview_status": source.preview_status,
        } for source in sources if source.status != "not_used"],
        "steps": [{
            "id": step.id,
            "logical_key": step.logical_key,
            "title": step.title,
            "question": step.question,
            "step_type": step.step_type,
            "status": step.status,
            "dependencies": step.dependencies or [],
            "attempt": step.attempt,
            "safe_error_message": step.safe_error_message,
            "data_preview": (step.execution_spec or {}).get("data_preview", []),
            "row_count": (step.execution_spec or {}).get("row_count"),
            "logic_plan": (step.execution_spec or {}).get("logic_plan", {}),
            "verification": (step.execution_spec or {}).get("verification", {}),
        } for step in steps],
        "artifacts": [{
            "id": artifact.id,
            "step_id": artifact.step_id,
            "artifact_type": artifact.artifact_type,
            "version": artifact.version,
            "schema": artifact.schema_json or [],
            **({"data": artifact.data_json or []} if include_artifact_data else {}),
            "preview": artifact.preview_json or [],
            "profile": artifact.profile_json or {},
            "row_count": artifact.row_count,
            "column_count": artifact.column_count,
            "is_truncated": artifact.is_truncated,
            "source": artifact.source_snapshot or {},
            "created_at": artifact.created_at,
        } for artifact in artifacts],
        "reports": [{
            "id": report.id,
            "version": report.version,
            "status": report.status,
            "title": report.title,
            "summary": report.summary,
            "sections": report.sections or [],
            "result_blocks": report.result_blocks or [],
            "claims": report.claims or [],
            "suggestions": report.suggestions or [],
            "verification": report.verification or {},
        } for report in reports],
    }
