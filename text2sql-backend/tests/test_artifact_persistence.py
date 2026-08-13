from core.models import AnalysisSource, AnalysisStep, ResultArtifact, Tenant, User
from repositories.analysis import build_run_snapshot, create_run
from services.analysis.legacy_bridge import record_artifact, record_sources


def test_record_artifact_is_deduplicated_and_visible_in_snapshot(test_db, monkeypatch):
    test_db.add(Tenant(id="tenant_a", customer_id="tenant_a", settings={}))
    test_db.add(User(username="alice", tenant_id="tenant_a", password_hash="x", role="user"))
    run = create_run(
        test_db,
        tenant_id="tenant_a",
        username="alice",
        session_id="s1",
        db_name="db1",
        question="统计销售",
        trigger_mode="auto",
        policy_snapshot={},
        context_snapshot={},
    )
    test_db.commit()

    class NonClosingSession:
        def __init__(self, session):
            self._session = session

        def __getattr__(self, name):
            return getattr(self._session, name)

        def close(self):
            pass

    # The bridge owns its own session; point it at a non-closing test proxy.
    monkeypatch.setattr(
        "services.analysis.legacy_bridge.SessionLocal",
        lambda: NonClosingSession(test_db),
    )
    rows = [{"区域": "华东", "销售额": 10}]
    first = record_artifact(run.id, "tenant_a", "alice", title="区域销售", data=rows)
    second = record_artifact(run.id, "tenant_a", "alice", title="区域销售", data=rows)

    assert first["id"] == second["id"]
    snapshot = build_run_snapshot(test_db, run, include_artifact_data=True)
    assert len(snapshot["artifacts"]) == 1
    assert snapshot["artifacts"][0]["data"] == rows


def test_record_artifact_creates_immutable_version_chain(test_db, monkeypatch):
    test_db.add(Tenant(id="tenant_a", customer_id="tenant_a", settings={}))
    test_db.add(User(username="alice", tenant_id="tenant_a", password_hash="x", role="user"))
    run = create_run(
        test_db, tenant_id="tenant_a", username="alice", session_id="s1",
        db_name="db1", question="统计销售", trigger_mode="auto",
        policy_snapshot={}, context_snapshot={},
    )
    test_db.add(AnalysisStep(
        id="step_query", run_id=run.id, logical_key="simple:query", step_type="sql",
        title="查询", status="COMPLETED", idempotency_key="step-query-key",
    ))
    test_db.commit()

    class NonClosingSession:
        def __init__(self, session): self._session = session
        def __getattr__(self, name): return getattr(self._session, name)
        def close(self): pass

    monkeypatch.setattr("services.analysis.legacy_bridge.SessionLocal", lambda: NonClosingSession(test_db))
    first = record_artifact(
        run.id, "tenant_a", "alice", title="查询结果",
        data=[{"value": 1}], step_logical_key="simple:query",
    )
    second = record_artifact(
        run.id, "tenant_a", "alice", title="查询结果",
        data=[{"value": 2}], step_logical_key="simple:query",
    )

    assert (first["version"], second["version"]) == (1, 2)
    snapshot = build_run_snapshot(test_db, run)
    assert "data" not in snapshot["artifacts"][0]
    artifacts = {item.id: item for item in test_db.query(ResultArtifact).all()}
    assert artifacts[second["id"]].supersedes_artifact_id == first["id"]


def test_source_physical_name_is_encrypted_at_rest(test_db, monkeypatch):
    test_db.add(Tenant(id="tenant_a", customer_id="tenant_a", settings={}))
    test_db.add(User(username="alice", tenant_id="tenant_a", password_hash="x", role="admin"))
    run = create_run(
        test_db, tenant_id="tenant_a", username="alice", session_id="s1",
        db_name="db1", question="订单", trigger_mode="auto",
        policy_snapshot={}, context_snapshot={},
    )
    test_db.commit()

    class NonClosingSession:
        def __init__(self, session): self._session = session
        def __getattr__(self, name): return getattr(self._session, name)
        def close(self): pass

    monkeypatch.setattr("services.analysis.legacy_bridge.SessionLocal", lambda: NonClosingSession(test_db))
    record_sources(run.id, "tenant_a", "alice", [{
        "source_key": "orders",
        "internal_physical_name": "orders",
        "display_name": "订单数据",
    }])

    stored = test_db.query(AnalysisSource).one()
    assert stored.source_key.startswith("src:v1:")
    assert stored.physical_name is None
    assert stored.physical_name_encrypted.startswith("enc:v1:")
    assert "orders" not in stored.physical_name_encrypted
    snapshot = build_run_snapshot(test_db, run, include_physical_names=True)
    assert snapshot["sources"][0]["physical_name"] == "orders"
