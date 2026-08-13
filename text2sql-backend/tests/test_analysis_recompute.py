from core.models import AnalysisStep, ResultArtifact, Tenant, User
from repositories.analysis import create_run
from services.analysis.recompute import create_downstream_recompute_branch


def test_filter_recompute_creates_traceable_child_without_overwriting_parent(test_db):
    test_db.add(Tenant(id="tenant_recompute", customer_id="tenant_recompute", settings={}))
    test_db.add(User(username="analyst", tenant_id="tenant_recompute", password_hash="x", role="user"))
    parent = create_run(
        test_db,
        tenant_id="tenant_recompute",
        username="analyst",
        session_id="session-1",
        db_name="sales",
        question="分析各区域销售及利润变化",
        trigger_mode="auto",
        policy_snapshot={"max_sql_steps": 8},
        context_snapshot={},
    )
    upstream = AnalysisStep(
        id="step_upstream", run_id=parent.id, logical_key="subtask:1", title="区域销售",
        question="统计区域销售", step_type="sql", status="COMPLETED", dependencies=[],
        idempotency_key=f"{parent.id}:subtask:1",
    )
    downstream = AnalysisStep(
        id="step_downstream", run_id=parent.id, logical_key="subtask:2", title="利润变化",
        question="分析筛选范围内利润变化", step_type="sql", status="STALE",
        dependencies=[upstream.id],
        idempotency_key=f"{parent.id}:subtask:2",
    )
    artifact = ResultArtifact(
        id="artifact_filtered", run_id=parent.id, step_id=upstream.id,
        tenant_id="tenant_recompute", username="analyst", db_name="sales",
        artifact_type="table", version=2,
        schema_json=[{"field_id": "region", "label": "区域", "logical_type": "text"}],
        data_json=[{"region": "华东"}], preview_json=[{"region": "华东"}],
        source_snapshot={"title": "区域销售"}, row_count=1, column_count=1,
        content_hash="filtered",
    )
    test_db.add_all([upstream, downstream, artifact])
    test_db.flush()

    child = create_downstream_recompute_branch(
        test_db,
        parent=parent,
        filtered_artifact=artifact,
        filters=[{"field_id": "region", "operator": "eq", "value": "华东"}],
        impacted_step_ids=[downstream.id],
        idempotency_key="recompute-key",
    )
    test_db.commit()

    assert child.parent_run_id == parent.id
    assert child.root_run_id == parent.id
    assert child.mode == "recompute"
    assert child.context_snapshot["filtered_artifact_id"] == artifact.id
    assert child.context_snapshot["impacted_step_ids"] == [downstream.id]
    assert "区域 等于 \"华东\"" in child.question
    assert "利润变化" in child.question
    assert downstream.status == "STALE"
    duplicate = create_downstream_recompute_branch(
        test_db,
        parent=parent,
        filtered_artifact=artifact,
        filters=[],
        impacted_step_ids=[],
        idempotency_key="recompute-key",
    )
    assert duplicate.id == child.id
