from core.models import AnalysisStep, Tenant, User
from repositories.analysis import build_run_snapshot, create_run
from services.analysis.legacy_bridge import persist_adaptive_step, persist_pipeline_event, record_artifact


class NonClosingSession:
    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def close(self):
        pass


def test_complex_plan_and_results_are_recoverable(test_db, monkeypatch):
    test_db.add(Tenant(id="tenant_a", customer_id="tenant_a", settings={}))
    test_db.add(User(username="alice", tenant_id="tenant_a", password_hash="x", role="user"))
    run = create_run(
        test_db,
        tenant_id="tenant_a",
        username="alice",
        session_id="s1",
        db_name="db1",
        question="比较销售额和利润率",
        trigger_mode="auto",
        policy_snapshot={},
        context_snapshot={},
    )
    test_db.commit()
    monkeypatch.setattr(
        "services.analysis.legacy_bridge.SessionLocal",
        lambda: NonClosingSession(test_db),
    )

    persist_pipeline_event(run.id, "tenant_a", "alice", "analysis_plan", {
        "mode": "complex",
        "steps": [
            {"id": 1, "title": "销售额", "detail": "统计销售额", "dependencies": [], "execution": "sql"},
            {"id": 2, "title": "利润率", "detail": "计算利润率", "dependencies": [1], "execution": "derived"},
        ],
    })
    persist_pipeline_event(run.id, "tenant_a", "alice", "subtask_started", {"id": 1})
    persist_pipeline_event(run.id, "tenant_a", "alice", "subtask_result", {
        "id": 1, "status": "done", "row_count": 1, "data_preview": [{"销售额": 100}],
    })
    artifact = record_artifact(
        run.id, "tenant_a", "alice", title="销售额", data=[{"销售额": 100}],
        query_sql="SELECT 100 AS 销售额", step_logical_key="subtask:1",
    )

    snapshot = build_run_snapshot(test_db, run)
    first, second = snapshot["steps"]
    assert first["status"] == "COMPLETED"
    assert first["data_preview"] == [{"销售额": 100}]
    assert second["status"] == "READY"
    assert second["dependencies"] == [first["id"]]
    stored = test_db.query(AnalysisStep).filter(AnalysisStep.id == first["id"]).one()
    assert snapshot["artifacts"][0]["step_id"] == stored.id
    assert artifact["row_count"] == 1


def test_adaptive_followup_is_bounded_and_depends_on_first_result(test_db, monkeypatch):
    test_db.add(Tenant(id="tenant_b", customer_id="tenant_b", settings={}))
    test_db.add(User(username="bob", tenant_id="tenant_b", password_hash="x", role="user"))
    run = create_run(
        test_db, tenant_id="tenant_b", username="bob", session_id="s2", db_name="db1",
        question="分析销售分布", trigger_mode="auto", policy_snapshot={}, context_snapshot={},
    )
    test_db.commit()
    monkeypatch.setattr(
        "services.analysis.legacy_bridge.SessionLocal",
        lambda: NonClosingSession(test_db),
    )
    persist_pipeline_event(run.id, "tenant_b", "bob", "analysis_plan", {
        "mode": "simple", "logic_plan": {"steps": [{"label": "查询销售"}]},
    })
    persist_pipeline_event(run.id, "tenant_b", "bob", "data_ready", {
        "title": "查询结果", "data": [{"销售额": 10}],
    })
    decision = {"action": "derive_numeric_summary", "title": "关键数值范围", "max_steps": 1}
    first_id = persist_adaptive_step(run.id, "tenant_b", "bob", decision, status="RUNNING")
    second_id = persist_adaptive_step(
        run.id, "tenant_b", "bob", decision, status="COMPLETED",
        data_preview=[{"指标": "销售额", "平均值": 10}],
    )

    snapshot = build_run_snapshot(test_db, run)
    assert first_id == second_id
    assert len(snapshot["steps"]) == 2
    assert snapshot["steps"][1]["dependencies"] == [snapshot["steps"][0]["id"]]
    assert snapshot["steps"][1]["status"] == "COMPLETED"
