"""Database-backed leases preventing duplicate analysis execution across workers."""

from __future__ import annotations

import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from core.models import AnalysisRun
from repositories.analysis import append_event


TERMINAL = {"COMPLETED", "COMPLETED_DATA_ONLY", "FAILED", "CANCELLED", "INTERRUPTED", "RECOVERY_REQUIRED"}


def try_acquire_run_lease(db: Session, run_id: str, owner: str, ttl_seconds: int = 45) -> bool:
    now = datetime.datetime.utcnow()
    expires = now + datetime.timedelta(seconds=max(10, ttl_seconds))
    updated = db.query(AnalysisRun).filter(
        AnalysisRun.id == run_id,
        ~AnalysisRun.status.in_(TERMINAL),
        or_(AnalysisRun.lease_owner.is_(None), AnalysisRun.lease_expires_at.is_(None), AnalysisRun.lease_expires_at < now),
    ).update({
        AnalysisRun.lease_owner: owner,
        AnalysisRun.lease_expires_at: expires,
        AnalysisRun.heartbeat_at: now,
    }, synchronize_session=False)
    db.commit()
    return updated == 1


def renew_run_lease(db: Session, run_id: str, owner: str, ttl_seconds: int = 45) -> bool:
    now = datetime.datetime.utcnow()
    updated = db.query(AnalysisRun).filter(
        AnalysisRun.id == run_id,
        AnalysisRun.lease_owner == owner,
        ~AnalysisRun.status.in_(TERMINAL),
    ).update({
        AnalysisRun.lease_expires_at: now + datetime.timedelta(seconds=max(10, ttl_seconds)),
        AnalysisRun.heartbeat_at: now,
    }, synchronize_session=False)
    db.commit()
    return updated == 1


def release_run_lease(db: Session, run_id: str, owner: str) -> None:
    db.query(AnalysisRun).filter(
        AnalysisRun.id == run_id,
        AnalysisRun.lease_owner == owner,
    ).update({
        AnalysisRun.lease_owner: None,
        AnalysisRun.lease_expires_at: None,
    }, synchronize_session=False)
    db.commit()


def mark_expired_runs_recoverable(db: Session, now: datetime.datetime | None = None) -> list[str]:
    now = now or datetime.datetime.utcnow()
    runs = db.query(AnalysisRun).filter(
        ~AnalysisRun.status.in_(TERMINAL | {"CREATED", "RECOVERY_REQUIRED"}),
        AnalysisRun.lease_expires_at.isnot(None),
        AnalysisRun.lease_expires_at < now,
    ).all()
    ids = []
    for run in runs:
        run.status = "RECOVERY_REQUIRED"
        run.lease_owner = None
        run.lease_expires_at = None
        append_event(db, run, "run.recovery_required", {
            "message": "检测到执行器心跳中断，任务已停止自动推进，可从已有结果创建恢复分支。",
            "heartbeat_at": run.heartbeat_at.isoformat() if run.heartbeat_at else None,
        })
        ids.append(run.id)
    db.commit()
    return ids
