from unittest.mock import MagicMock
import asyncio

import pandas as pd
import sqlglot
from sqlglot import exp

from core.state import app_state
from core.config import get_default_tenant_settings
from core.models import TableSemanticCard
from routers import database as database_router
from routers.database import _build_table_ddl_map, get_database_tables
from schemas.payloads import DataAssetImportRequest, SemanticCardBatchGenerateRequest


def test_build_table_ddl_map_includes_mysql_table_comment():
    tenant_id = "asset_comment_tenant"
    app_state.active_db_names[tenant_id] = "mysql: demo_db"

    tenant_vn = MagicMock()
    tenant_vn.config = {"dialect": "mysql"}

    def run_sql(sql):
        if "information_schema.tables" in sql:
            return pd.DataFrame([
                ["orders", "订单主表"],
            ])
        if "information_schema.columns" in sql:
            return pd.DataFrame([
                ["orders", "id", "bigint", "主键"],
                ["orders", "amount", "decimal", "订单金额"],
            ])
        raise AssertionError(f"unexpected sql: {sql}")

    tenant_vn.run_sql.side_effect = run_sql

    try:
        ddl_map = _build_table_ddl_map(tenant_vn, ["orders"], tenant_id)
    finally:
        app_state.active_db_names.pop(tenant_id, None)

    assert ddl_map["orders"].startswith("CREATE TABLE `orders`")
    assert "`id` bigint /* 主键 */" in ddl_map["orders"]
    assert "`amount` decimal /* 订单金额 */" in ddl_map["orders"]
    assert ddl_map["orders"].endswith("/* 订单主表 */;")
    assert isinstance(sqlglot.parse_one(ddl_map["orders"], read="mysql"), exp.Create)


def test_get_database_tables_uses_clickhouse_table_comment():
    tenant_id = "asset_list_comment_tenant"
    tenant_vn = MagicMock()
    tenant_vn.config = {"dialect": "clickhouse"}
    tenant_vn.run_sql.return_value = pd.DataFrame([
        ["orders", "订单主表", "MergeTree"],
    ])
    tenant_vn.get_training_data.return_value = None

    app_state.vn_instances[tenant_id] = tenant_vn
    app_state.active_db_names[tenant_id] = "clickhouse: demo_db"

    try:
        result = asyncio.run(get_database_tables({"tenant_id": tenant_id}))
    finally:
        app_state.vn_instances.pop(tenant_id, None)
        app_state.active_db_names.pop(tenant_id, None)

    assert result["tables"] == [
        {"name": "orders", "comment": "订单主表", "type": "table"},
    ]


def test_batch_semantic_card_generation_skips_existing_cards_by_default(
    test_db, test_tenant, monkeypatch,
):
    assert get_default_tenant_settings()["semantic_card_batch_regenerate_existing"] is False
    test_db.add(TableSemanticCard(
        id="existing-orders-card",
        tenant_id="test_tenant",
        data_source_id="",
        table_name="orders",
        card_json={"business_name": "订单"},
    ))
    test_db.commit()

    def unexpected_llm_call(_settings):
        raise AssertionError("all selected tables already have cards; the LLM must not be called")

    monkeypatch.setattr(database_router, "_semantic_card_llm", unexpected_llm_call)
    result = asyncio.run(database_router.generate_table_semantic_cards_batch(
        SemanticCardBatchGenerateRequest(tables=["orders"]),
        current_user={"tenant_id": "test_tenant", "username": "admin", "role": "admin"},
        db=test_db,
    ))

    assert result["success_count"] == 0
    assert result["skipped_count"] == 1
    assert result["failed_count"] == 0
    assert result["results"][0]["status"] == "skipped"


def test_import_data_assets_only_restores_existing_database_objects(
    test_db, test_tenant, monkeypatch,
):
    tenant_id = "test_tenant"
    tenant_vn = MagicMock()
    tenant_vn.config = {"dialect": "sqlite"}
    app_state.vn_instances[tenant_id] = tenant_vn
    indexed = []

    monkeypatch.setattr(
        database_router,
        "_build_table_ddl_map",
        lambda _vn, names, _tenant_id: {
            name: "CREATE TABLE orders (id INTEGER);" if name == "orders" else ""
            for name in names
        },
    )
    monkeypatch.setattr(
        database_router,
        "_replace_table_ddl",
        lambda _vn, name, ddl: indexed.append((name, ddl)) or f"ddl-{name}",
    )
    monkeypatch.setattr(database_router, "bump_rag_knowledge_revision", lambda: None)

    try:
        result = asyncio.run(database_router.import_data_assets(
            DataAssetImportRequest(assets=[
                {
                    "name": "orders",
                    "ddl": "CREATE TABLE orders (legacy_col TEXT);",
                    "semantic_card": {"business_name": "订单", "metrics": ["订单数"]},
                },
                {
                    "name": "missing_view",
                    "ddl": "CREATE VIEW missing_view AS SELECT 1;",
                    "semantic_card": {"business_name": "不存在的视图"},
                },
            ]),
            current_user={"tenant_id": tenant_id, "username": "admin", "role": "admin"},
            db=test_db,
        ))
    finally:
        app_state.vn_instances.pop(tenant_id, None)

    assert result["imported_count"] == 1
    assert result["skipped"] == [
        {"name": "missing_view", "reason": "当前数据库中不存在同名表或视图"},
    ]
    assert indexed[0][0] == "orders"
    assert "legacy_col" not in indexed[0][1]
    assert "业务名称：订单" in indexed[0][1]
    card = test_db.query(TableSemanticCard).filter(
        TableSemanticCard.table_name == "orders",
    ).one()
    assert card.generated_by == "import"
    assert card.card_json["metrics"] == ["订单数"]
    assert test_db.query(TableSemanticCard).filter(
        TableSemanticCard.table_name == "missing_view",
    ).count() == 0
