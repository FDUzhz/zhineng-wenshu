from unittest.mock import MagicMock
import asyncio

import pandas as pd
import sqlglot
from sqlglot import exp

from core.state import app_state
from routers.database import _build_table_ddl_map, get_database_tables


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
    assert ddl_map["orders"].endswith("/* table comment: 订单主表 */;")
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
