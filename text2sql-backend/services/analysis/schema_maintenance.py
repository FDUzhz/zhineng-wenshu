"""Small idempotent schema upgrades required before analysis startup scans."""

from __future__ import annotations

from sqlalchemy import DateTime, JSON, String, Text, inspect, text

from services.analysis.metadata_security import encrypt_physical_name, source_storage_key


def ensure_analysis_runtime_schema(engine) -> list[str]:
    """Add backward-compatible columns that ``create_all`` cannot add to old tables."""
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    applied: list[str] = []

    def add_missing(table_name: str, definitions: dict[str, object]) -> None:
        if table_name not in table_names:
            return
        existing = {column["name"] for column in inspect(engine).get_columns(table_name)}
        for column_name, column_type in definitions.items():
            if column_name in existing:
                continue
            compiled_type = column_type.compile(dialect=engine.dialect)
            with engine.begin() as connection:
                connection.execute(text(
                    f"ALTER TABLE {table_name} ADD COLUMN {column_name} {compiled_type}"
                ))
            applied.append(f"{table_name}.{column_name}")

    add_missing("result_artifacts", {"data_json": JSON(), "query_sql": Text()})
    add_missing("analysis_sources", {"physical_name_encrypted": Text()})
    add_missing("analysis_runs", {
        "idempotency_key": String(200),
        "lease_owner": String(200),
        "lease_expires_at": DateTime(),
        "heartbeat_at": DateTime(),
        "first_artifact_at": DateTime(),
        "report_completed_at": DateTime(),
    })
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_analysis_run_owner_idempotency "
            "ON analysis_runs (tenant_id, username, idempotency_key)"
        ))
        if "analysis_sources" in table_names:
            occupied_keys = {
                (row["run_id"], row["source_key"])
                for row in connection.execute(text(
                    "SELECT run_id, source_key FROM analysis_sources WHERE physical_name IS NULL"
                )).mappings().all()
            }
            rows = connection.execute(text(
                "SELECT id, run_id, source_key, physical_name, physical_name_encrypted "
                "FROM analysis_sources WHERE physical_name IS NOT NULL"
            )).mappings().all()
            for row in rows:
                physical_name = row["physical_name"]
                storage_key = source_storage_key(row["run_id"], physical_name)
                if (row["run_id"], storage_key) in occupied_keys:
                    # Historical case-variant duplicates must not make startup
                    # fail. Keep their keys opaque and unique; future writes
                    # converge on the canonical entry.
                    storage_key = source_storage_key(row["run_id"], f"{physical_name}\0{row['id']}")
                occupied_keys.add((row["run_id"], storage_key))
                connection.execute(text(
                    "UPDATE analysis_sources SET source_key = :source_key, "
                    "physical_name_encrypted = :encrypted, physical_name = NULL WHERE id = :id"
                ), {
                    "id": row["id"],
                    "source_key": storage_key,
                    "encrypted": row["physical_name_encrypted"] or encrypt_physical_name(physical_name),
                })
    return applied
