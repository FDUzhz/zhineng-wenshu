"""Recoverable retention cleanup for expired analysis details."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from core.models import AnalysisEvent, AnalysisSource, InsightReport, ResultArtifact


def cleanup_expired_analysis_data(
    db: Session,
    *,
    now: datetime.datetime | None = None,
    event_retention_days: int = 30,
    batch_size: int = 1000,
) -> dict:
    now = now or datetime.datetime.utcnow()
    protected_artifact_ids = set()
    for report in db.query(InsightReport).all():
        protected_artifact_ids.update(report.artifact_ids or [])
    expired = db.query(ResultArtifact).filter(
        ResultArtifact.expires_at.isnot(None),
        ResultArtifact.expires_at < now,
    ).order_by(ResultArtifact.expires_at.asc()).limit(max(1, min(batch_size, 5000))).all()
    removable = [artifact for artifact in expired if artifact.id not in protected_artifact_ids]
    removable_ids = {artifact.id for artifact in removable}
    if removable_ids:
        sources = db.query(AnalysisSource).filter(
            AnalysisSource.preview_artifact_id.in_(removable_ids)
        ).all()
        for source in sources:
            source.preview_artifact_id = None
            source.preview_status = "expired"
        for artifact in removable:
            db.delete(artifact)

    cutoff = now - datetime.timedelta(days=max(1, event_retention_days))
    old_event_ids = [item[0] for item in db.query(AnalysisEvent.id).filter(
        AnalysisEvent.created_at < cutoff
    ).order_by(AnalysisEvent.id.asc()).limit(max(1, min(batch_size, 5000))).all()]
    deleted_events = 0
    if old_event_ids:
        deleted_events = db.query(AnalysisEvent).filter(AnalysisEvent.id.in_(old_event_ids)).delete(
            synchronize_session=False
        )
    db.commit()
    return {"deleted_artifacts": len(removable), "deleted_events": int(deleted_events or 0)}
