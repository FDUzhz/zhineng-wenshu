import datetime

from core.models import AnalysisEvent, InsightReport, ResultArtifact, Tenant, User
from repositories.analysis import append_event, create_run, new_id
from services.analysis.retention import cleanup_expired_analysis_data


def test_retention_deletes_expired_unreferenced_artifact_but_keeps_report_evidence(test_db):
    test_db.add(Tenant(id="tenant_ret", customer_id="tenant_ret", settings={}))
    test_db.add(User(username="ret_user", tenant_id="tenant_ret", password_hash="x", role="user"))
    run = create_run(
        test_db, tenant_id="tenant_ret", username="ret_user", session_id="s", db_name="db",
        question="q", trigger_mode="auto", policy_snapshot={}, context_snapshot={},
    )
    old = datetime.datetime.utcnow() - datetime.timedelta(days=60)
    keep = ResultArtifact(
        id="art_keep", run_id=run.id, tenant_id="tenant_ret", username="ret_user", db_name="db",
        artifact_type="table", version=1, row_count=1, column_count=1,
        content_hash="keep", expires_at=old,
    )
    remove = ResultArtifact(
        id="art_remove", run_id=run.id, tenant_id="tenant_ret", username="ret_user", db_name="db",
        artifact_type="table", version=1, row_count=1, column_count=1,
        content_hash="remove", expires_at=old,
    )
    test_db.add_all([keep, remove])
    test_db.add(InsightReport(
        id=new_id("report"), run_id=run.id, version=1, status="completed",
        artifact_ids=[keep.id], created_at=old,
    ))
    event = append_event(test_db, run, "old.event", {})
    event_id = event.id
    event.created_at = old
    test_db.commit()

    result = cleanup_expired_analysis_data(test_db, now=datetime.datetime.utcnow(), event_retention_days=30)

    assert result == {"deleted_artifacts": 1, "deleted_events": 1}
    assert test_db.query(ResultArtifact).filter(ResultArtifact.id == keep.id).first() is not None
    assert test_db.query(ResultArtifact).filter(ResultArtifact.id == remove.id).first() is None
    assert test_db.query(AnalysisEvent).filter(AnalysisEvent.id == event_id).first() is None
