from sqlalchemy import create_engine, inspect, text

from services.analysis.schema_maintenance import ensure_analysis_runtime_schema


def test_runtime_schema_upgrade_is_idempotent_for_existing_database():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE analysis_runs ("
            "id VARCHAR(64) PRIMARY KEY, tenant_id VARCHAR(50), username VARCHAR(50))"
        ))
        connection.execute(text(
            "CREATE TABLE result_artifacts (id VARCHAR(64) PRIMARY KEY)"
        ))
        connection.execute(text(
            "CREATE TABLE analysis_sources ("
            "id VARCHAR(64) PRIMARY KEY, run_id VARCHAR(64), source_key VARCHAR(300), "
            "physical_name VARCHAR(500))"
        ))
        connection.execute(text(
            "INSERT INTO analysis_sources (id, run_id, source_key, physical_name) "
            "VALUES ('src1', 'run1', 'orders', 'orders')"
        ))

    first = ensure_analysis_runtime_schema(engine)
    second = ensure_analysis_runtime_schema(engine)

    assert "analysis_runs.lease_owner" in first
    assert "result_artifacts.data_json" in first
    assert second == []
    run_columns = {item["name"] for item in inspect(engine).get_columns("analysis_runs")}
    artifact_columns = {item["name"] for item in inspect(engine).get_columns("result_artifacts")}
    source_columns = {item["name"] for item in inspect(engine).get_columns("analysis_sources")}
    assert {"idempotency_key", "lease_expires_at", "heartbeat_at"} <= run_columns
    assert {"data_json", "query_sql"} <= artifact_columns
    assert "physical_name_encrypted" in source_columns
    with engine.connect() as connection:
        source = connection.execute(text(
            "SELECT source_key, physical_name, physical_name_encrypted FROM analysis_sources WHERE id = 'src1'"
        )).mappings().one()
    assert source["source_key"].startswith("src:v1:")
    assert source["physical_name"] is None
    assert source["physical_name_encrypted"].startswith("enc:v1:")
