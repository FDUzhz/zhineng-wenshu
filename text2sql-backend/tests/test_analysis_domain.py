import pytest

from core.models import AnalysisRun, AnalysisStep, Tenant, User
from repositories.analysis import append_event, build_run_snapshot, create_run, get_owned_run, list_events
from routers.analysis import interrupt_analysis_run, skip_analysis_step
from schemas.analysis import InterruptAnalysisRunRequest
from services.analysis.state_machine import InvalidRunTransition, transition_run


def _seed_owner(db):
    db.add(Tenant(id="tenant_a", customer_id="tenant_a", settings={}))
    db.add(User(username="alice", tenant_id="tenant_a", password_hash="x", role="user"))
    db.commit()


def test_run_event_sequence_and_snapshot(test_db):
    _seed_owner(test_db)
    run = create_run(
        test_db,
        tenant_id="tenant_a",
        username="alice",
        session_id="session_1",
        db_name="db_1",
        question="分析销售",
        trigger_mode="auto",
        policy_snapshot={"max_sql_steps": 8},
        context_snapshot={},
    )
    first = append_event(test_db, run, "run.created", {"message": "已创建"})
    transition_run(run, "DISCOVERING_SOURCES")
    second = append_event(test_db, run, "run.status_changed", {"status": run.status})
    test_db.commit()

    assert (first.seq, second.seq) == (1, 2)
    assert [event.seq for event in list_events(test_db, run.id, after_seq=1)] == [2]
    snapshot = build_run_snapshot(test_db, run)
    assert snapshot["status"] == "DISCOVERING_SOURCES"
    assert snapshot["event_seq"] == 2


def test_owned_run_is_tenant_and_user_scoped(test_db):
    _seed_owner(test_db)
    run = create_run(
        test_db,
        tenant_id="tenant_a",
        username="alice",
        session_id="session_1",
        db_name="db_1",
        question="分析销售",
        trigger_mode="auto",
        policy_snapshot={},
        context_snapshot={},
    )
    test_db.commit()

    assert get_owned_run(test_db, run.id, "tenant_a", "alice") is not None
    assert get_owned_run(test_db, run.id, "tenant_a", "bob") is None
    assert get_owned_run(test_db, run.id, "tenant_b", "alice") is None


def test_invalid_state_transition_is_rejected():
    run = AnalysisRun(id="run_test", status="CREATED")

    with pytest.raises(InvalidRunTransition):
        transition_run(run, "COMPLETED")


def test_failed_step_can_be_skipped_without_changing_run(test_db):
    _seed_owner(test_db)
    run = create_run(
        test_db, tenant_id="tenant_a", username="alice", session_id="session_1",
        db_name="db_1", question="分析销售", trigger_mode="auto",
        policy_snapshot={}, context_snapshot={},
    )
    step = AnalysisStep(
        id="step_failed", run_id=run.id, logical_key="sales", step_type="sql_query",
        title="销售明细", status="FAILED", idempotency_key="step_failed_key",
    )
    test_db.add(step)
    test_db.commit()

    response = skip_analysis_step(
        run.id, step.id,
        current_user={"tenant_id": "tenant_a", "username": "alice", "role": "user"},
        db=test_db,
    )

    assert response["status"] == "SKIPPED"
    assert test_db.get(AnalysisStep, step.id).status == "SKIPPED"
    assert get_owned_run(test_db, run.id, "tenant_a", "alice").status == "CREATED"


def test_interrupt_marks_unstarted_steps_cancelled_by_user(test_db):
    _seed_owner(test_db)
    run = create_run(
        test_db, tenant_id="tenant_a", username="alice", session_id="session_1",
        db_name="db_1", question="分析销售", trigger_mode="auto",
        policy_snapshot={}, context_snapshot={},
    )
    run.status = "PLANNING"
    steps = [
        AnalysisStep(id="step_pending", run_id=run.id, logical_key="a", step_type="sql", title="A", status="PENDING", idempotency_key="a"),
        AnalysisStep(id="step_ready", run_id=run.id, logical_key="b", step_type="sql", title="B", status="READY", idempotency_key="b"),
        AnalysisStep(id="step_running", run_id=run.id, logical_key="c", step_type="sql", title="C", status="RUNNING", idempotency_key="c"),
    ]
    test_db.add_all(steps)
    test_db.commit()

    response = interrupt_analysis_run(
        run.id, InterruptAnalysisRunRequest(reason="stop", rejected_source_ids=[]),
        current_user={"tenant_id": "tenant_a", "username": "alice", "role": "user"},
        db=test_db,
    )

    assert response["cancelled_step_count"] == 2
    assert test_db.get(AnalysisStep, "step_pending").status == "CANCELLED_BY_USER"
    assert test_db.get(AnalysisStep, "step_ready").status == "CANCELLED_BY_USER"
    assert test_db.get(AnalysisStep, "step_running").status == "RUNNING"
