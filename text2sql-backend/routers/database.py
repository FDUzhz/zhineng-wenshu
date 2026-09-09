"""
数据库管理与训练路由模块。

提供多数据源连接、表发现与训练、系统配置等核心功能：
- 支持 SQLite / MySQL / PostgreSQL / SQL Server / ClickHouse / CSV 多种数据源
- 自动提取表结构(DDL)并训练到向量库
- 数据源管理与切换
- 租户系统设置管理
"""

import os
import urllib.request
import shutil
import sqlite3
import time
import asyncio
import pandas as pd
import re
import json
import uuid
import datetime
from openai import OpenAI
from vanna.chromadb.chromadb_vector import deterministic_uuid
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session

from schemas.payloads import (
    DBConnectRequest, TrainTablesRequest, DataSourceSwitchRequest, SystemSettingsRequest,
    SemanticCardGenerateRequest, SemanticCardBatchGenerateRequest, SemanticCardUpdateRequest,
    DataAssetImportRequest,
)
from core.state import app_state
from core.vanna_custom import CustomizedVanna
from core.tenant_isolation import resolve_tenant_customer_id
from core.security import get_current_user

from core.db import get_db
from core.models import Tenant, TableSemanticCard
from core.config import get_default_tenant_settings, get_effective_tenant_settings, get_platform_settings, DATA_DIR
from services.business_kb_migration import migrate_source_documentation_once
from services.chat_support import bump_rag_knowledge_revision
from services.sql_execution import install_cancellable_runner
from services.ddl_utils import ddl_has_columns, render_create_table_ddl
from services.rag_retriever import extract_table_names_from_ddl, load_training_records_from_collections
from services.table_semantic_cards import (
    build_semantic_card_prompt,
    enrich_ddl_with_semantic_card,
    extract_json_object,
    normalize_semantic_card,
)

router = APIRouter()


def _tenant_effective_settings(db: Session, tenant: Tenant | None) -> dict:
    return get_effective_tenant_settings(tenant.settings if tenant else None, get_platform_settings(db))


def _active_source_id(tenant: Tenant | None) -> str:
    return str(((tenant.settings or {}) if tenant else {}).get("default_data_source_id") or "")


def _require_asset_permission(current_user: dict, db: Session, tenant: Tenant | None):
    settings = _tenant_effective_settings(db, tenant)
    policies = settings.get("rbac_policies", {}).get(current_user.get("role", ""), [])
    if current_user.get("role") != "admin" and "manage_asset" not in policies:
        raise HTTPException(status_code=403, detail="无权管理数据资产语义卡片")


def _serialize_semantic_card(record: TableSemanticCard) -> dict:
    return {
        "id": record.id,
        **normalize_semantic_card(record.card_json, table_name=record.table_name),
        "data_source_id": record.data_source_id,
        "generated_by": record.generated_by,
        "model_name": record.model_name or "",
        "updated_at": record.updated_at.isoformat() + "Z" if record.updated_at else None,
    }


def _replace_table_ddl(tenant_vn, table_name: str, enriched_ddl: str) -> str:
    """Replace all remembered DDL variants for one table with the latest card-enriched DDL."""
    normalized = str(table_name or "").lower()
    previous_rows = load_training_records_from_collections(tenant_vn, "ddl")
    # Write the new document first. If embedding/upsert fails, the last usable
    # schema remains available instead of leaving a retrieval gap.
    new_id = _train_ddl_with_upsert(tenant_vn, enriched_ddl)
    for row in previous_rows:
        names = extract_table_names_from_ddl(row.get("content", ""))
        if normalized in names and row.get("id") and str(row["id"]) != str(new_id):
            tenant_vn.remove_training_data(id=str(row["id"]))
    return new_id

# 向后兼容：确保旧版 app_state 对象具有必需的属性
if not hasattr(app_state, 'active_db_names'):
    app_state.active_db_names = {}
if not hasattr(app_state, 'active_db_types'):
    app_state.active_db_types = {}


def _configure_sqlite_runner(tenant_vn, sqlite_path: str):
    """Use one SQLite connection per query so timeout cancellation is safe."""

    def execute(sql, _query_id, register_cancel):
        conn = sqlite3.connect(sqlite_path, check_same_thread=False)
        register_cancel(conn.interrupt)
        try:
            return pd.read_sql_query(sql, conn)
        finally:
            conn.close()

    tenant_vn.dialect = "SQLite"
    install_cancellable_runner(tenant_vn, execute)


def _configure_mysql_runner(tenant_vn, source: dict):
    import pymysql
    import pymysql.cursors

    def execute(sql, _query_id, register_cancel):
        conn = pymysql.connect(
            host=source.get("host"),
            user=source.get("username"),
            password=source.get("password"),
            database=source.get("database"),
            port=int(source.get("port") or 3306),
            cursorclass=pymysql.cursors.DictCursor,
        )

        def cancel():
            # Use a separate control connection: sharing the busy query socket
            # across threads is unsafe. MySQL users may kill their own session.
            control = None
            try:
                control = pymysql.connect(
                    host=source.get("host"),
                    user=source.get("username"),
                    password=source.get("password"),
                    database=source.get("database"),
                    port=int(source.get("port") or 3306),
                )
                control.kill(conn.thread_id())
            except Exception:
                conn.close()
            finally:
                if control is not None:
                    control.close()

        register_cancel(cancel)
        try:
            with conn.cursor() as cursor:
                cursor.execute(sql)
                rows = cursor.fetchall()
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                return pd.DataFrame(rows, columns=columns)
        finally:
            conn.close()

    tenant_vn.dialect = "MySQL"
    install_cancellable_runner(tenant_vn, execute)


def _configure_postgres_runner(tenant_vn, source: dict):
    import psycopg2

    def execute(sql, _query_id, register_cancel):
        conn = psycopg2.connect(
            host=source.get("host"),
            dbname=source.get("database"),
            user=source.get("username"),
            password=source.get("password"),
            port=int(source.get("port") or 5432),
        )
        register_cancel(conn.cancel)
        try:
            with conn.cursor() as cursor:
                cursor.execute(sql)
                rows = cursor.fetchall()
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
                return pd.DataFrame(rows, columns=columns)
        finally:
            conn.close()

    tenant_vn.dialect = "PostgreSQL"
    install_cancellable_runner(tenant_vn, execute)


def _train_ddl_with_upsert(tenant_vn, ddl: str) -> str:
    """
    Train DDL idempotently.

    Vanna's Chroma add_ddl uses deterministic_uuid(ddl) as the collection id.
    Re-training the same DDL can therefore fail with a duplicate-id error even
    though the desired final state already exists. Use Chroma upsert when
    available, then fall back to delete + train for older vector stores.
    """
    ddl_id = deterministic_uuid(ddl) + "-ddl"
    ddl_collection = getattr(tenant_vn, "ddl_collection", None)
    if ddl_collection is not None and hasattr(ddl_collection, "upsert"):
        ddl_collection.upsert(
            documents=ddl,
            embeddings=tenant_vn.generate_embedding(ddl),
            ids=ddl_id,
        )
        return ddl_id

    try:
        return tenant_vn.train(ddl=ddl)
    except Exception:
        tenant_vn.remove_training_data(id=ddl_id)
        return tenant_vn.train(ddl=ddl)


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _normalize_db_comment(value) -> str:
    if value is None or not pd.notna(value):
        return ""
    comment = str(value).strip()
    if comment.lower() in ["nan", "none", "null"]:
        return ""
    return " ".join(comment.split())


def _fetch_table_comment_map(tenant_vn, table_names: list[str], tenant_id: str) -> dict[str, str]:
    dialect = tenant_vn.config.get('dialect', 'sqlite')
    if dialect == 'sqlite' or not table_names:
        return {}

    active_db_name = app_state.active_db_names.get(tenant_id, "")
    db_name = active_db_name.split(":")[-1].strip() if ":" in active_db_name else ""
    table_list_str = ",".join(_sql_literal(t) for t in table_names)
    actual_tables_map = {t.lower(): t for t in table_names}

    if dialect == 'mysql':
        sql = (
            "SELECT TABLE_NAME, TABLE_COMMENT "
            "FROM information_schema.tables "
            f"WHERE table_schema = {_sql_literal(db_name)} AND TABLE_NAME IN ({table_list_str})"
        )
    elif dialect == 'postgresql':
        sql = (
            "SELECT c.relname, obj_description(c.oid) "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE n.nspname = 'public' AND c.relname IN ({table_list_str})"
        )
    elif dialect == 'sqlserver':
        sql = (
            "SELECT o.name, CAST(ep.value AS NVARCHAR(MAX)) "
            "FROM sys.objects o "
            "LEFT JOIN sys.extended_properties ep "
            "ON ep.major_id = o.object_id AND ep.minor_id = 0 AND ep.name = 'MS_Description' "
            f"WHERE o.type IN ('U', 'V') AND o.name IN ({table_list_str})"
        )
    elif dialect == 'clickhouse':
        sql = (
            "SELECT name, comment "
            "FROM system.tables "
            f"WHERE database = currentDatabase() AND name IN ({table_list_str})"
        )
    else:
        return {}

    try:
        df = tenant_vn.run_sql(sql)
    except Exception:
        return {}

    comment_map = {}
    for _, row in df.iterrows():
        t_name = str(row.iloc[0])
        comment = _normalize_db_comment(row.iloc[1])
        if not comment:
            continue
        target_t = actual_tables_map.get(t_name.lower(), t_name)
        comment_map[target_t] = comment
    return comment_map


def _build_table_ddl_map(tenant_vn, table_names: list[str], tenant_id: str) -> dict[str, str]:
    """
    Read column metadata from the active datasource and build simple DDL text.

    The returned DDL is used by both AI training and the data asset manager's
    preview/export actions so the user sees the same structure that is trained.
    """
    if not table_names:
        return {}

    dialect = tenant_vn.config.get('dialect', 'sqlite')
    active_db_name = app_state.active_db_names.get(tenant_id, "")
    db_name = active_db_name.split(":")[-1].strip() if ":" in active_db_name else ""

    actual_tables_map = {t.lower(): t for t in table_names}
    table_dict: dict[str, list[tuple[str, str, str]]] = {t: [] for t in table_names}
    table_comment_map = _fetch_table_comment_map(tenant_vn, table_names, tenant_id)

    if dialect == 'sqlite':
        for table_name in table_names:
            df_pragma = tenant_vn.run_sql(f"PRAGMA table_info({_sql_literal(table_name)})")
            cols = []
            for _, row in df_pragma.iterrows():
                col_name = str(row.iloc[1])
                raw_type = str(row.iloc[2])
                col_type = raw_type if raw_type and raw_type.lower() not in ["nan", "none", "null"] else "TEXT"
                cols.append((col_name, col_type, ""))
            if cols:
                table_dict[table_name] = cols
    else:
        table_list_str = ",".join(_sql_literal(t) for t in table_names)
        if dialect == 'mysql':
            sql = (
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_COMMENT "
                "FROM information_schema.columns "
                f"WHERE table_schema = {_sql_literal(db_name)} AND TABLE_NAME IN ({table_list_str})"
            )
        elif dialect == 'postgresql':
            sql = (
                "SELECT table_name, column_name, data_type, '' "
                "FROM information_schema.columns "
                f"WHERE table_schema = 'public' AND table_name IN ({table_list_str})"
            )
        elif dialect == 'sqlserver':
            sql = (
                "SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, '' "
                f"FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME IN ({table_list_str})"
            )
        elif dialect == 'clickhouse':
            sql = (
                "SELECT table AS TABLE_NAME, name AS COLUMN_NAME, type AS DATA_TYPE, comment "
                f"FROM system.columns WHERE database = currentDatabase() AND table IN ({table_list_str})"
            )
        else:
            raise HTTPException(status_code=400, detail="不支持的数据库")

        df = tenant_vn.run_sql(sql)
        for _, row in df.iterrows():
            t = str(row.iloc[0])
            c_name = str(row.iloc[1])
            c_type = str(row.iloc[2])
            c_comment = _normalize_db_comment(row.iloc[3])
            target_t = t
            if t not in table_dict:
                if t.lower() in actual_tables_map:
                    target_t = actual_tables_map[t.lower()]
                else:
                    table_dict[target_t] = []

            table_dict[target_t].append((c_name, c_type, c_comment))

    ddl_map = {}
    for t_name, cols in table_dict.items():
        ddl_map[t_name] = render_create_table_ddl(
            table_name=t_name,
            columns=cols,
            table_comment=table_comment_map.get(t_name, ""),
        )
    return ddl_map


def _normalize_source_id(db_type: str, host: str, port: int, database: str) -> str:
    """
    根据连接参数生成唯一的数据源 ID。

    将 (db_type, host, port, database) 组合归一化，
    去除非字母数字字符，确保 ID 可用作文件名和标识符。
    """
    raw = f"{db_type}_{host}_{port}_{database}".lower()
    return re.sub(r'[^a-z0-9_]+', '_', raw)


def _build_public_source(source: dict) -> dict:
    """
    构建可安全返回前端的数据源信息。

    过滤掉密码等敏感字段，仅返回连接所需的公开信息。
    """
    return {
        "id": source.get("id"), "name": source.get("name"), "db_type": source.get("db_type"),
        "host": source.get("host"), "port": source.get("port"), "username": source.get("username"),
        "database": source.get("database"), "sqlite_path": source.get("sqlite_path"),
        "csv_path": source.get("csv_path"), "csv_table_name": source.get("csv_table_name")
    }


def _connect_with_source_config(source: dict, tenant_id: str):
    """
    根据数据源配置建立数据库连接并初始化租户 VN 实例。

    支持的数据源类型及其处理逻辑：
    - sqlite_sample: 连接 Chinook 示例数据库（内置演示用）
    - sqlite_file: 连接用户指定的 SQLite 文件
    - csv_file: 将 CSV 文件导入临时 SQLite 后连接
    - mysql / postgresql: 使用 Vanna 原生连接方法
    - sqlserver / clickhouse: 通过 SQLAlchemy / clickhouse-connect 自定义连接

    每种数据源类型都会：
    1. 创建独立的 ChromaDB 向量存储路径（确保租户隔离）
    2. 创建 CustomizedVanna 实例并注册到 app_state
    3. 记录活跃数据源名称和类型

    Args:
        source: 数据源配置字典，含 db_type, host, port, username, password 等
        tenant_id: 租户唯一标识
    """
    db_type = source.get("db_type")

    # ---- SQLite 示例数据库 ----
    if db_type == "sqlite_sample":
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlite', 'path': os.path.join(DATA_DIR, f'chroma_{tenant_id}_sample')})
        tenant_vn.allow_llm_to_see_data = True
        sqlite_path = os.path.join(DATA_DIR, "Chinook.sqlite")
        if not os.path.exists(sqlite_path):
            urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)
        _configure_sqlite_runner(tenant_vn, sqlite_path)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = "示例音乐库 (Chinook)"
        app_state.active_db_types[tenant_id] = "sqlite"
        return

    # ---- SQLite 文件 ----
    if db_type == "sqlite_file":
        sqlite_path = source.get("sqlite_path")
        if not sqlite_path or not os.path.exists(sqlite_path):
            raise HTTPException(status_code=400, detail=f"SQLite 文件不存在: {sqlite_path}")
        safe_db_name = os.path.basename(sqlite_path).replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_sqlite_{safe_db_name}")
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlite', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        _configure_sqlite_runner(tenant_vn, sqlite_path)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"sqlite: {os.path.basename(sqlite_path)}"
        app_state.active_db_types[tenant_id] = "sqlite"
        return

    # ---- CSV 文件（导入到临时 SQLite） ----
    if db_type == "csv_file":
        csv_path = source.get("csv_path")
        if not csv_path or not os.path.exists(csv_path):
            raise HTTPException(status_code=400, detail=f"CSV 文件不存在: {csv_path}")
        table_name = re.sub(r'[^a-zA-Z0-9_]+', '_', (source.get("csv_table_name") or os.path.basename(csv_path).split('.')[0] or "csv_data"))
        cache_sqlite = os.path.join(DATA_DIR, f"csv_cache_{_normalize_source_id('csv', csv_path, 0, table_name)}.sqlite")
        conn = sqlite3.connect(cache_sqlite)
        try:
            df = pd.read_csv(csv_path)
            if df.empty:
                raise HTTPException(status_code=400, detail="CSV 文件为空，无法挂载")
            df.to_sql(table_name, conn, if_exists='replace', index=False)
        finally:
            conn.close()
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_csv_{table_name}")
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlite', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        _configure_sqlite_runner(tenant_vn, cache_sqlite)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"csv: {os.path.basename(csv_path)}"
        app_state.active_db_types[tenant_id] = "csv"
        return

    # ---- SQL Server ----
    if db_type == "sqlserver":
        try:
            from sqlalchemy import create_engine
        except Exception:
            raise HTTPException(status_code=500, detail="缺少 SQL Server 依赖")
        host, port, username, password, database = source.get("host"), source.get("port") or 1433, source.get("username"), source.get("password"), source.get("database")
        safe_db_name = f"sqlserver_{database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_{safe_db_name}")
        engine = create_engine(f"mssql+pymssql://{username}:{password}@{host}:{port}/{database}", pool_pre_ping=True)
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlserver', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        # 每条查询持有独立连接；超时时优先调用 DBAPI cancel。
        def sqlserver_execute(sql: str, _query_id: str, register_cancel):
            with engine.connect() as conn:
                driver_conn = getattr(conn.connection, "driver_connection", conn.connection)

                def cancel():
                    cancel_method = getattr(driver_conn, "cancel", None)
                    if callable(cancel_method):
                        cancel_method()
                    else:
                        conn.invalidate()

                register_cancel(cancel)
                return pd.read_sql_query(sql, conn)
        install_cancellable_runner(tenant_vn, sqlserver_execute)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"sqlserver: {database}"
        app_state.active_db_types[tenant_id] = "sqlserver"
        return

    # ---- ClickHouse ----
    if db_type == "clickhouse":
        try:
            import clickhouse_connect
        except Exception:
            raise HTTPException(status_code=500, detail="缺少 ClickHouse 依赖")
        host, port, username, password, database = source.get("host"), source.get("port") or 8123, source.get("username") or "default", source.get("password") or "", source.get("database") or "default"
        safe_db_name = f"clickhouse_{database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_{safe_db_name}")
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'clickhouse', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        def new_clickhouse_client():
            """One HTTP session per query; clickhouse-connect clients are not thread-safe."""
            return clickhouse_connect.get_client(
                host=host,
                port=port,
                username=username,
                password=password,
                database=database,
            )

        def clickhouse_execute(sql: str, query_id: str, register_cancel):
            query_client = new_clickhouse_client()

            def cancel():
                # KILL must use a different session from the running query.
                cancel_client = new_clickhouse_client()
                try:
                    cancel_client.command(f"KILL QUERY WHERE query_id = '{query_id}' SYNC")
                finally:
                    cancel_client.close()

            register_cancel(cancel)
            try:
                # clickhouse-connect 1.0.x has a broken ``query_df`` path
                # (it expects QueryResult.df_result, which does not exist).
                # ``query`` plus explicit DataFrame construction is supported
                # across driver versions and preserves the server column names.
                result = query_client.query(sql, transport_settings={"query_id": query_id})
                return pd.DataFrame(result.result_rows, columns=result.column_names)
            finally:
                query_client.close()

        install_cancellable_runner(tenant_vn, clickhouse_execute)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"clickhouse: {database}"
        app_state.active_db_types[tenant_id] = "clickhouse"
        return

    # ---- MySQL / PostgreSQL（使用 Vanna 原生连接） ----
    vector_db_path = None
    try:
        safe_db_name = f"{db_type}_{source.get('database', '')}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_{safe_db_name}")
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': db_type, 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        if db_type == "mysql":
            _configure_mysql_runner(tenant_vn, source)
        elif db_type == "postgresql":
            _configure_postgres_runner(tenant_vn, source)
        else:
            raise HTTPException(status_code=400, detail="不支持的数据库")
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"{db_type}: {source.get('database')}"
        app_state.active_db_types[tenant_id] = db_type
    except HTTPException:
        raise
    except Exception as e:
        # 连接失败时清理可能半创建的向量库目录
        if vector_db_path and os.path.exists(vector_db_path):
            shutil.rmtree(vector_db_path, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"数据库连接失败: {str(e)}")


@router.get("/api/status")
def get_system_status(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前租户的系统状态概览。

    返回活跃数据源、LLM 配置状态等关键信息，供前端状态栏展示。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()

    settings = _tenant_effective_settings(db, tenant)
    saved_llms = settings.get("saved_llms", [])

    llm_configured = len(saved_llms) > 0
    current_llm_name = saved_llms[0]["model"] if llm_configured else ""

    return {
        "active_db": app_state.active_db_names.get(tenant_id, ""),
        "active_db_type": app_state.active_db_types.get(tenant_id, "sqlite"),
        "llm_configured": llm_configured,
        "current_llm": current_llm_name
    }


@router.post("/api/connect_sample_db")
async def connect_sample_db(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    连接到示例 Chinook 音乐库数据库。

    自动下载 Chinook.sqlite 并注册为数据源，
    同时更新租户的 saved_data_sources 配置。
    """
    tenant_id = current_user["tenant_id"]
    try:
        sample_source = {"id": "sample_chinook", "name": "示例音乐库 (Chinook)", "db_type": "sqlite_sample"}
        await asyncio.to_thread(_connect_with_source_config, sample_source, tenant_id)

        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if not tenant:
            tenant = Tenant(id=tenant_id, settings=get_default_tenant_settings())
            db.add(tenant)

        settings = dict(tenant.settings) if tenant.settings else get_default_tenant_settings()

        saved_sources = settings.get("saved_data_sources", [])
        if not any(s.get("id") == "sample_chinook" for s in saved_sources):
            saved_sources.append(sample_source)

        settings["saved_data_sources"] = saved_sources
        settings["default_data_source_id"] = "sample_chinook"

        tenant.settings = settings
        db.commit()
        migrate_source_documentation_once(
            db,
            tenant,
            tenant_id,
            "sample_chinook",
            app_state.vn_instances[tenant_id],
        )

        return {"status": "success", "message": "已成功挂载示例音乐库"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换示例数据库失败: {str(e)}")


@router.post("/api/connect_db")
async def connect_db(req: DBConnectRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    连接新的业务数据源。

    根据 db_type 构建唯一 source_id 和显示名称，
    建立连接后可选保存到租户的 saved_data_sources 配置中。

    如果 req.save_source 为 True，数据源将被持久化并设为默认。
    """
    tenant_id = current_user["tenant_id"]

    # 根据数据源类型构建 source_id 和显示名称
    if req.db_type == "sqlite_file":
        if not req.sqlite_path:
            raise HTTPException(status_code=400, detail="请选择 SQLite 文件路径")
        source_id = _normalize_source_id(req.db_type, req.sqlite_path, 0, os.path.basename(req.sqlite_path))
        source_name = req.source_name or f"SQLite - {os.path.basename(req.sqlite_path)}"
    elif req.db_type == "csv_file":
        if not req.csv_path:
            raise HTTPException(status_code=400, detail="请选择 CSV 文件路径")
        table_name = req.csv_table_name or os.path.basename(req.csv_path).split('.')[0] or "csv_data"
        source_id = _normalize_source_id(req.db_type, req.csv_path, 0, table_name)
        source_name = req.source_name or f"CSV - {os.path.basename(req.csv_path)}"
    else:
        if not req.host or not req.port or not req.username or not req.database:
            raise HTTPException(status_code=400, detail="请完整填写数据库连接信息")
        source_id = _normalize_source_id(req.db_type, req.host, req.port, req.database)
        source_name = req.source_name or f"{req.db_type.upper()} - {req.database}@{req.host}:{req.port}"

    source = {
        "id": source_id, "name": source_name, "db_type": req.db_type,
        "host": req.host, "port": req.port, "username": req.username,
        "password": req.password, "database": req.database,
        "sqlite_path": req.sqlite_path, "csv_path": req.csv_path,
        "csv_table_name": req.csv_table_name, "updated_at": int(time.time())
    }

    # 异步建立连接
    await asyncio.to_thread(_connect_with_source_config, source, tenant_id)

    # 持久化保存数据源配置
    if req.save_source:
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if not tenant:
            tenant = Tenant(id=tenant_id, settings=get_default_tenant_settings())
            db.add(tenant)

        settings = dict(tenant.settings) if tenant.settings else get_default_tenant_settings()

        saved_sources = settings.get("saved_data_sources", [])
        replaced = False
        for idx, existing in enumerate(saved_sources):
            if existing.get("id") == source_id:
                saved_sources[idx] = source
                replaced = True
                break
        if not replaced:
            saved_sources.append(source)

        settings["saved_data_sources"] = saved_sources
        settings["default_data_source_id"] = source_id
        tenant.settings = settings
        db.commit()
        migrate_source_documentation_once(
            db,
            tenant,
            tenant_id,
            source_id,
            app_state.vn_instances[tenant_id],
        )

    return {"status": "success", "message": f"成功挂载数据源: {source_name}", "source_id": source_id}


@router.get("/api/data_sources")
def list_data_sources(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前租户的所有已保存数据源。

    返回数据源列表（过滤敏感字段）和当前默认数据源 ID。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = tenant.settings if tenant and tenant.settings else {}

    saved_sources = settings.get("saved_data_sources", [])
    return {
        "data": [_build_public_source(s) for s in saved_sources],
        "default_data_source_id": settings.get("default_data_source_id", "")
    }


@router.post("/api/data_sources/switch")
def switch_data_source(req: DataSourceSwitchRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    切换到指定的数据源。

    从已保存的数据源列表中查找目标，建立连接并更新默认数据源 ID。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="当前企业租户不存在，请联系管理员")

    settings = dict(tenant.settings) if tenant and tenant.settings else {}

    saved_sources = settings.get("saved_data_sources", [])
    source = next((s for s in saved_sources if s.get("id") == req.source_id), None)
    if not source:
        raise HTTPException(status_code=404, detail="目标数据源不存在")

    _connect_with_source_config(source, tenant_id)
    settings["default_data_source_id"] = source.get("id", "")

    tenant.settings = settings
    db.commit()
    migrate_source_documentation_once(
        db,
        tenant,
        tenant_id,
        source.get("id", ""),
        app_state.vn_instances[tenant_id],
    )

    return {"status": "success", "message": f"已切换到数据源: {source.get('name')}", "active_db": app_state.active_db_names.get(tenant_id, ""), "source_id": source.get("id")}


@router.delete("/api/data_sources/{source_id}")
def delete_data_source(source_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    删除指定数据源。

    如果删除的是当前默认数据源，自动切换到第一个可用数据源（如果有的话），
    否则清空活跃数据源状态。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()

    if not tenant:
        raise HTTPException(status_code=404, detail="当前企业租户不存在")

    settings = dict(tenant.settings) if tenant and tenant.settings else {}

    saved_sources = settings.get("saved_data_sources", [])
    new_sources = [s for s in saved_sources if s.get("id") != source_id]
    if len(new_sources) == len(saved_sources):
        raise HTTPException(status_code=404, detail="数据源不存在")

    deleted_was_default = settings.get("default_data_source_id") == source_id
    settings["saved_data_sources"] = new_sources
    if deleted_was_default:
        if new_sources:
            # 有剩余数据源：自动切换到第一个
            fallback_source = new_sources[0]
            settings["default_data_source_id"] = fallback_source.get("id", "")
            _connect_with_source_config(fallback_source, tenant_id)
        else:
            # 无剩余数据源：清空状态
            settings["default_data_source_id"] = ""
            app_state.active_db_names[tenant_id] = ""
            app_state.active_db_types[tenant_id] = "sqlite"

    tenant.settings = settings
    db.query(TableSemanticCard).filter(
        TableSemanticCard.tenant_id == tenant_id,
        TableSemanticCard.data_source_id == source_id,
    ).delete(synchronize_session=False)
    db.commit()
    if deleted_was_default and new_sources:
        migrate_source_documentation_once(
            db,
            tenant,
            tenant_id,
            fallback_source.get("id", ""),
            app_state.vn_instances[tenant_id],
        )

    return {
        "status": "success",
        "message": "数据源已删除",
        "active_db": app_state.active_db_names.get(tenant_id, ""),
        "active_db_type": app_state.active_db_types.get(tenant_id, "sqlite"),
        "default_data_source_id": settings.get("default_data_source_id", "")
    }


@router.get("/api/table_semantic_cards")
def list_table_semantic_cards(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    _require_asset_permission(current_user, db, tenant)
    source_id = _active_source_id(tenant)
    records = db.query(TableSemanticCard).filter(
        TableSemanticCard.tenant_id == tenant_id,
        TableSemanticCard.data_source_id == source_id,
    ).order_by(TableSemanticCard.table_name.asc()).all()
    return {"cards": [_serialize_semantic_card(item) for item in records]}


@router.get("/api/table_semantic_cards/{table_name}")
def get_table_semantic_card(
    table_name: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    _require_asset_permission(current_user, db, tenant)
    record = db.query(TableSemanticCard).filter(
        TableSemanticCard.tenant_id == tenant_id,
        TableSemanticCard.data_source_id == _active_source_id(tenant),
        TableSemanticCard.table_name == table_name,
    ).first()
    if not record:
        raise HTTPException(status_code=404, detail="该表尚未生成业务语义卡片")
    return {"card": _serialize_semantic_card(record)}


def _upsert_semantic_card_record(
    db: Session,
    tenant_id: str,
    source_id: str,
    table_name: str,
    card: dict,
    *,
    generated_by: str,
    model_name: str = "",
) -> TableSemanticCard:
    record = db.query(TableSemanticCard).filter(
        TableSemanticCard.tenant_id == tenant_id,
        TableSemanticCard.data_source_id == source_id,
        TableSemanticCard.table_name == table_name,
    ).first()
    now = datetime.datetime.utcnow()
    if record is None:
        record = TableSemanticCard(
            id=f"tsc_{uuid.uuid4().hex}", tenant_id=tenant_id,
            data_source_id=source_id, table_name=table_name, created_at=now,
        )
        db.add(record)
    record.card_json = normalize_semantic_card(card, table_name=table_name)
    record.generated_by = generated_by
    record.model_name = model_name
    record.updated_at = now
    db.commit()
    db.refresh(record)
    return record


def _semantic_card_business_docs(tenant_id: str, username: str, query: str) -> list[str]:
    """Retrieve only the business knowledge relevant to this table."""
    try:
        from routers.knowledge import get_business_kb_instance, get_global_business_kb_instance
        from services.rag_retriever import _filter_rule_docs_by_scope, filter_rule_docs_by_relevance
        docs = []
        docs.extend(get_global_business_kb_instance().get_related_documentation(question=query) or [])
        docs.extend(get_business_kb_instance(tenant_id).get_related_documentation(question=query) or [])
        docs = _filter_rule_docs_by_scope(docs, username, tenant_id)
        filtered = filter_rule_docs_by_relevance(query, docs)[:8]
        # Table/column names often have no lexical overlap with business terms.
        # Preserve scoped vector hits when the keyword gate would discard all
        # knowledge, otherwise card generation would silently ignore the KB.
        return filtered or list(dict.fromkeys(docs))[:8]
    except Exception:
        return []


def _index_semantic_card(tenant_id: str, table_name: str, card: dict) -> str:
    tenant_vn = app_state.get_vn(tenant_id)
    ddl_map = _build_table_ddl_map(tenant_vn, [table_name], tenant_id)
    ddl = ddl_map.get(table_name, "")
    if not ddl_has_columns(ddl, tenant_vn.config.get("dialect", "")):
        raise HTTPException(status_code=400, detail="数据源未返回可用的表结构")
    return _replace_table_ddl(tenant_vn, table_name, enrich_ddl_with_semantic_card(ddl, card))


def _semantic_card_llm(settings: dict) -> tuple[dict, OpenAI]:
    llms = settings.get("saved_llms") or []
    default_id = settings.get("default_llm_id") or ""
    target = next((item for item in llms if item.get("id") == default_id), None) or (llms[0] if llms else None)
    if not target:
        raise HTTPException(status_code=400, detail="未配置可用的大模型")
    timeout = max(10.0, min(float(settings.get("llm_timeout_sec", 100)), 180.0))
    return target, OpenAI(
        api_key=target["api_key"], base_url=target["base_url"],
        timeout=timeout, max_retries=0,
    )


async def _generate_semantic_card_content(
    *,
    tenant_id: str,
    username: str,
    table_name: str,
    target: dict,
    client: OpenAI,
) -> dict:
    tenant_vn = app_state.get_vn(tenant_id)
    ddl_map = await asyncio.to_thread(_build_table_ddl_map, tenant_vn, [table_name], tenant_id)
    ddl = ddl_map.get(table_name, "")
    if not ddl_has_columns(ddl, tenant_vn.config.get("dialect", "")):
        raise ValueError("未读取到可用的表结构")
    knowledge_query = f"{table_name} {ddl[:5000]}"
    docs = await asyncio.to_thread(
        _semantic_card_business_docs, tenant_id, username, knowledge_query
    )
    prompt = build_semantic_card_prompt(table_name, ddl, docs)

    def call_llm():
        response = client.chat.completions.create(
            model=target["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
        )
        return normalize_semantic_card(
            extract_json_object(response.choices[0].message.content or ""),
            table_name=table_name,
        )

    return await asyncio.to_thread(call_llm)


@router.post("/api/table_semantic_cards/generate")
async def generate_table_semantic_card(
    req: SemanticCardGenerateRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")
    _require_asset_permission(current_user, db, tenant)
    table_name = str(req.table_name or "").strip()
    if not table_name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
        raise HTTPException(status_code=400, detail="表名不合法")

    settings = _tenant_effective_settings(db, tenant)
    target, client = _semantic_card_llm(settings)
    try:
        card = await _generate_semantic_card_content(
            tenant_id=tenant_id,
            username=str(current_user.get("username") or ""),
            table_name=table_name,
            target=target,
            client=client,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"业务语义生成失败：{str(exc)[:300]}")
    record = _upsert_semantic_card_record(
        db, tenant_id, _active_source_id(tenant), table_name, card,
        generated_by="llm", model_name=str(target.get("model") or ""),
    )
    try:
        await asyncio.to_thread(_index_semantic_card, tenant_id, table_name, card)
        index_status = "updated"
        bump_rag_knowledge_revision()
    except Exception as exc:
        index_status = "failed"
        index_warning = str(exc)[:300]
    return {
        "card": _serialize_semantic_card(record),
        "index_status": index_status,
        **({"warning": index_warning} if index_status == "failed" else {}),
    }


@router.post("/api/table_semantic_cards/generate_batch")
async def generate_table_semantic_cards_batch(
    req: SemanticCardBatchGenerateRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Generate cards concurrently, then persist and index every successful table."""
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")
    _require_asset_permission(current_user, db, tenant)

    tables = []
    seen = set()
    for raw_name in req.tables or []:
        table_name = str(raw_name or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
            raise HTTPException(status_code=400, detail=f"表名不合法：{table_name or '(空)'}")
        if table_name.lower() not in seen:
            seen.add(table_name.lower())
            tables.append(table_name)
    if not tables:
        raise HTTPException(status_code=400, detail="请选择要生成语义卡片的表")
    if len(tables) > 200:
        raise HTTPException(status_code=400, detail="单次最多批量生成 200 张表")

    settings = _tenant_effective_settings(db, tenant)
    regenerate_existing = bool(settings.get("semantic_card_batch_regenerate_existing", False))
    source_id = _active_source_id(tenant)
    existing_cards = {
        item.table_name.lower(): item
        for item in db.query(TableSemanticCard).filter(
            TableSemanticCard.tenant_id == tenant_id,
            TableSemanticCard.data_source_id == source_id,
            TableSemanticCard.table_name.in_(tables),
        ).all()
    }
    tables_to_generate = [
        table_name for table_name in tables
        if regenerate_existing or table_name.lower() not in existing_cards
    ]

    target = None
    client = None
    if tables_to_generate:
        target, client = _semantic_card_llm(settings)
    semaphore = asyncio.Semaphore(3)
    username = str(current_user.get("username") or "")

    async def generate_one(table_name: str) -> dict:
        async with semaphore:
            try:
                card = await _generate_semantic_card_content(
                    tenant_id=tenant_id, username=username, table_name=table_name,
                    target=target, client=client,
                )
                return {"table_name": table_name, "card": card}
            except Exception as exc:
                return {"table_name": table_name, "error": str(exc)[:300]}

    generated = await asyncio.gather(*(generate_one(table_name) for table_name in tables_to_generate))
    generated_by_table = {item["table_name"].lower(): item for item in generated}
    results = []
    index_updated = False
    for table_name in tables:
        existing = existing_cards.get(table_name.lower())
        if existing is not None and not regenerate_existing:
            results.append({
                "table_name": table_name,
                "status": "skipped",
                "reason": "该表已有业务语义卡片，当前配置不重新生成",
                "card": _serialize_semantic_card(existing),
            })
            continue
        item = generated_by_table[table_name.lower()]
        if item.get("error"):
            results.append({**item, "status": "failed"})
            continue
        card = item["card"]
        try:
            record = _upsert_semantic_card_record(
                db, tenant_id, source_id, table_name, card,
                generated_by="llm", model_name=str(target.get("model") or ""),
            )
        except Exception as exc:
            db.rollback()
            results.append({"table_name": table_name, "status": "failed", "error": f"保存失败：{str(exc)[:260]}"})
            continue
        try:
            await asyncio.to_thread(_index_semantic_card, tenant_id, table_name, card)
            index_status = "updated"
            index_updated = True
            warning = None
        except Exception as exc:
            index_status = "failed"
            warning = str(exc)[:300]
        results.append({
            "table_name": table_name,
            "status": "success",
            "card": _serialize_semantic_card(record),
            "index_status": index_status,
            **({"warning": warning} if warning else {}),
        })
    if index_updated:
        bump_rag_knowledge_revision()
    success_count = sum(item.get("status") == "success" for item in results)
    skipped_count = sum(item.get("status") == "skipped" for item in results)
    failed_count = sum(item.get("status") == "failed" for item in results)
    index_failed_count = sum(
        item.get("status") == "success" and item.get("index_status") == "failed"
        for item in results
    )
    return {
        "total": len(tables),
        "success_count": success_count,
        "skipped_count": skipped_count,
        "failed_count": failed_count,
        "index_failed_count": index_failed_count,
        "results": results,
    }


@router.put("/api/table_semantic_cards/{table_name}")
async def update_table_semantic_card(
    table_name: str,
    req: SemanticCardUpdateRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")
    _require_asset_permission(current_user, db, tenant)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(table_name or "")):
        raise HTTPException(status_code=400, detail="表名不合法")
    card = normalize_semantic_card(req.model_dump(), table_name=table_name)
    record = _upsert_semantic_card_record(
        db, tenant_id, _active_source_id(tenant), table_name, card,
        generated_by="manual",
    )
    try:
        await asyncio.to_thread(_index_semantic_card, tenant_id, table_name, card)
        index_status = "updated"
        bump_rag_knowledge_revision()
    except Exception as exc:
        index_status = "failed"
        index_warning = str(exc)[:300]
    return {
        "card": _serialize_semantic_card(record),
        "index_status": index_status,
        **({"warning": index_warning} if index_status == "failed" else {}),
    }


@router.get("/api/tables")
async def get_database_tables(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    获取当前数据源的所有表列表。

    根据数据库方言执行对应的 information_schema 查询，
    返回表名、注释、类型（table/view）以及已训练的表的标记。
    """
    tenant_id = current_user["tenant_id"]
    try:
        tenant_vn = app_state.get_vn(tenant_id)
        dialect = tenant_vn.config.get('dialect', 'sqlite')
        active_db_name = app_state.active_db_names.get(tenant_id, "")
        # 从 "mysql: database_name" 格式中提取纯数据库名
        db_name = active_db_name.split(":")[-1].strip() if ":" in active_db_name else ""

        tables = []
        # 根据方言构建对应的查询 SQL
        if dialect == 'mysql':
            sql = f"SELECT TABLE_NAME, TABLE_COMMENT, TABLE_TYPE FROM information_schema.tables WHERE table_schema = {_sql_literal(db_name)} AND TABLE_TYPE IN ('BASE TABLE', 'VIEW') AND TABLE_NAME NOT LIKE '%_bak%' AND TABLE_NAME NOT LIKE '%_temp%'"
        elif dialect == 'postgresql':
            sql = (
                "SELECT t.table_name, obj_description(c.oid), t.table_type "
                "FROM information_schema.tables t "
                "LEFT JOIN pg_class c ON c.relname = t.table_name "
                "LEFT JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = t.table_schema "
                "WHERE t.table_schema = 'public' AND t.table_type IN ('BASE TABLE', 'VIEW') "
                "AND t.table_name NOT ILIKE '%_bak%' AND t.table_name NOT ILIKE '%_temp%'"
            )
        elif dialect == 'sqlserver':
            sql = (
                "SELECT t.TABLE_NAME, CAST(ep.value AS NVARCHAR(MAX)), t.TABLE_TYPE "
                "FROM INFORMATION_SCHEMA.TABLES t "
                "LEFT JOIN sys.objects o ON o.name = t.TABLE_NAME "
                "LEFT JOIN sys.schemas s ON s.schema_id = o.schema_id AND s.name = t.TABLE_SCHEMA "
                "LEFT JOIN sys.extended_properties ep "
                "ON ep.major_id = o.object_id AND ep.minor_id = 0 AND ep.name = 'MS_Description' "
                "WHERE t.TABLE_TYPE IN ('BASE TABLE', 'VIEW')"
            )
        elif dialect == 'clickhouse':
            sql = "SELECT name, comment, engine FROM system.tables WHERE database = currentDatabase()"
        elif dialect == 'sqlite':
            sql = "SELECT name, '', type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
        else:
            return {"tables": []}

        df = await asyncio.to_thread(tenant_vn.run_sql, sql)
        for _, row in df.iterrows():
            t_name, t_comment, t_type = str(row.iloc[0]), _normalize_db_comment(row.iloc[1]), str(row.iloc[2])
            tables.append({"name": t_name, "comment": t_comment, "type": "view" if "VIEW" in t_type.upper() else "table"})

        # 从向量库训练数据中提取已训练的表名
        trained_tables = []
        try:
            for row in load_training_records_from_collections(tenant_vn, "ddl"):
                object_name = row.get("object_name") or next(iter(extract_table_names_from_ddl(row.get("content", ""))), "")
                if object_name:
                    trained_tables.append(object_name)
        except Exception:
            pass

        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first() if hasattr(db, "query") else None
        cards = db.query(TableSemanticCard).filter(
            TableSemanticCard.tenant_id == tenant_id,
            TableSemanticCard.data_source_id == _active_source_id(tenant),
        ).all() if hasattr(db, "query") else []
        cards_by_table = {item.table_name.lower(): _serialize_semantic_card(item) for item in cards}
        for item in tables:
            card = cards_by_table.get(str(item.get("name") or "").lower())
            if card:
                item["semantic_card"] = card
                item["has_semantic_card"] = True
        return {"tables": tables, "trained_tables": trained_tables}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拉取失败: {str(e)}")


@router.post("/api/table_schemas")
async def get_table_schemas(
    req: TrainTablesRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    获取指定表或视图的结构定义。

    数据资产管家用于点击查看单个资产结构，以及批量导出已勾选资产。
    """
    tenant_id = current_user["tenant_id"]
    try:
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        _require_asset_permission(current_user, db, tenant)
        tenant_vn = app_state.get_vn(tenant_id)
        ddl_map = await asyncio.to_thread(_build_table_ddl_map, tenant_vn, req.tables, tenant_id)
        source_id = _active_source_id(tenant)
        cards = db.query(TableSemanticCard).filter(
            TableSemanticCard.tenant_id == tenant_id,
            TableSemanticCard.data_source_id == source_id,
            TableSemanticCard.table_name.in_(req.tables),
        ).all()
        cards_by_name = {item.table_name.lower(): _serialize_semantic_card(item) for item in cards}
        return {
            "schemas": [
                {
                    "name": table_name,
                    "ddl": ddl_map.get(table_name, ""),
                    "semantic_card": cards_by_name.get(table_name.lower()),
                }
                for table_name in req.tables
            ]
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"读取表结构失败: {str(e)}")


@router.post("/api/data_assets/import")
async def import_data_assets(
    req: DataAssetImportRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Restore exported DDL selections and semantic cards for existing objects only."""
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在，请重新登录")
    _require_asset_permission(current_user, db, tenant)

    if not req.assets:
        raise HTTPException(status_code=400, detail="导入文件中没有数据资产")
    if len(req.assets) > 500:
        raise HTTPException(status_code=400, detail="单次最多导入 500 个数据资产")

    unique_assets = []
    seen = set()
    for asset in req.assets:
        name = str(asset.name or "").strip()
        if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise HTTPException(status_code=400, detail=f"资产名称不合法：{name or '(空)'}")
        if name.lower() not in seen:
            seen.add(name.lower())
            unique_assets.append(asset)

    tenant_vn = app_state.get_vn(tenant_id)
    requested_names = [str(asset.name).strip() for asset in unique_assets]
    ddl_map = await asyncio.to_thread(_build_table_ddl_map, tenant_vn, requested_names, tenant_id)
    source_id = _active_source_id(tenant)
    existing_cards = {
        item.table_name.lower(): item.card_json
        for item in db.query(TableSemanticCard).filter(
            TableSemanticCard.tenant_id == tenant_id,
            TableSemanticCard.data_source_id == source_id,
        ).all()
    }
    imported = []
    skipped = []
    failed = []
    index_updated = False

    for asset in unique_assets:
        table_name = str(asset.name).strip()
        ddl = ddl_map.get(table_name, "")
        # The destination database is authoritative. Exported DDL is metadata
        # only; a missing physical table/view must never be introduced into RAG.
        if not ddl_has_columns(ddl, tenant_vn.config.get("dialect", "")):
            skipped.append({"name": table_name, "reason": "当前数据库中不存在同名表或视图"})
            continue

        card = normalize_semantic_card(asset.semantic_card, table_name=table_name)
        has_card = any(card.get(field) for field in (
            "business_name", "description", "grain", "aliases", "use_cases",
            "exclusions", "metrics", "dimensions", "joins",
        ))
        try:
            if has_card:
                _upsert_semantic_card_record(
                    db, tenant_id, source_id, table_name, card,
                    generated_by="import",
                )
            effective_card = card if has_card else existing_cards.get(table_name.lower())
            await asyncio.to_thread(
                _replace_table_ddl,
                tenant_vn,
                table_name,
                enrich_ddl_with_semantic_card(ddl, effective_card),
            )
            imported.append({"name": table_name, "semantic_card": card if has_card else None})
            index_updated = True
        except Exception as exc:
            failed.append({"name": table_name, "reason": str(exc)[:300]})

    if index_updated:
        bump_rag_knowledge_revision()
    return {
        "status": "success" if not failed else ("partial_success" if imported else "failed"),
        "imported_count": len(imported),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
    }


# ---- 表结构训练 ----

@router.post("/api/train_tables")
async def train_selected_tables(req: TrainTablesRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    训练选定表的结构到向量库。

    处理流程：
    1. 清空该数据源之前的 DDL 训练数据（避免旧表结构残留）
    2. 按方言查询每张表的列信息（列名、类型、注释）
    3. 构建 CREATE TABLE DDL 语句并训练到向量库

    训练后 LLM 在生成 SQL 时可通过 RAG 检索到相关表结构。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在，请重新登录")

    settings = _tenant_effective_settings(db, tenant)
    saved_llms = settings.get("saved_llms", [])
    default_id = settings.get("default_llm_id", "")

    # 选择用于训练的 LLM
    target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
    if not target_llm and saved_llms:
        target_llm = saved_llms[0]

    if not target_llm:
        raise HTTPException(status_code=400, detail="未检测到大模型配置，请先在中央控制台添加模型！")

    source_id = _active_source_id(tenant)
    semantic_cards = {
        item.table_name.lower(): item.card_json
        for item in db.query(TableSemanticCard).filter(
            TableSemanticCard.tenant_id == tenant_id,
            TableSemanticCard.data_source_id == source_id,
        ).all()
    }

    def _train():
        tenant_vn = app_state.get_vn(tenant_id)
        # 使用租户配置的 LLM 而非全局 client
        real_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        tenant_vn.client = real_client
        tenant_vn.config['model'] = target_llm["model"]

        # 注入数据隔离条件
        normalized_customer_id = resolve_tenant_customer_id(tenant)
        if normalized_customer_id:
            tenant_vn.config['isolation_customer_id'] = normalized_customer_id
            tenant_vn.isolation_customer_id = normalized_customer_id
            tenant_vn.config['isolation_field_name'] = 'CustomerId'
            tenant_vn.isolation_field_name = 'CustomerId'

        warnings = []

        # 清空旧 DDL 训练数据。单条删除失败不应中断后续训练，后续 upsert 会覆盖同 DDL 记录。
        try:
            for row in load_training_records_from_collections(tenant_vn, "ddl"):
                ddl_id = str(row.get("id") or "")
                if not ddl_id:
                    continue
                try:
                    tenant_vn.remove_training_data(id=ddl_id)
                except Exception as e:
                    warnings.append(f"旧 DDL 删除失败 {ddl_id}: {str(e)}")
        except Exception as e:
            warnings.append(f"读取旧 DDL 训练数据失败: {str(e)}")

        if not req.tables:
            return {"status": "success", "message": "已清空 AI 的表结构记忆", "warnings": warnings}

        ddl_map = _build_table_ddl_map(tenant_vn, req.tables, tenant_id)

        # 构建 DDL 并训练。逐表容错，避免部分成功后接口整体 500 造成前端误判。
        trained_count = 0
        failed_tables = []
        trained_tables = []
        for t_name, ddl_str in ddl_map.items():
            if not ddl_has_columns(ddl_str, tenant_vn.config.get('dialect', '')):
                failed_tables.append({
                    "table": t_name,
                    "error": "数据源未返回可验证的字段元数据，未写入 Schema 记忆",
                })
                continue
            try:
                enriched_ddl = enrich_ddl_with_semantic_card(
                    ddl_str, semantic_cards.get(str(t_name).lower())
                )
                ddl_id = _train_ddl_with_upsert(tenant_vn, enriched_ddl)
                trained_count += 1
                trained_tables.append({"table": t_name, "id": ddl_id})
            except Exception as e:
                failed_tables.append({"table": t_name, "error": str(e)})

        if failed_tables and trained_count == 0:
            return {
                "status": "failed",
                "message": "表结构同步失败，未成功写入任何表。",
                "trained_count": trained_count,
                "trained_tables": trained_tables,
                "failed_tables": failed_tables,
                "warnings": warnings,
            }

        if failed_tables:
            return {
                "status": "partial_success",
                "message": f"成功同步了 {trained_count} 张表，{len(failed_tables)} 张表失败。",
                "trained_count": trained_count,
                "trained_tables": trained_tables,
                "failed_tables": failed_tables,
                "warnings": warnings,
            }

        return {
            "status": "success",
            "message": f"成功同步了 {trained_count} 张表！",
            "trained_count": trained_count,
            "trained_tables": trained_tables,
            "failed_tables": [],
            "warnings": warnings,
        }

    try:
        return await asyncio.to_thread(_train)
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"训练报错: {str(e)}")


@router.get("/api/system_settings")
def get_system_settings(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前租户的系统设置。

    返回完整的 settings JSON，包括 LLM 列表、温度参数、缓存配置、
    RBAC 策略等。如果尚未设置 default_llm_id，自动补齐为第一个可用 LLM。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()

    settings = _tenant_effective_settings(db, tenant)
    has_llms = len(settings.get("saved_llms", [])) > 0
    if has_llms and not settings.get("default_llm_id"):
        settings["default_llm_id"] = settings["saved_llms"][0]["id"]

    return settings


@router.post("/api/system_settings")
def update_system_settings(req: SystemSettingsRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    更新当前租户的系统设置。

    仅更新请求中非 None 的字段，支持增量更新。
    设置变更后，会清除旧的 VN 实例缓存并重新连接数据源，
    确保新配置（如 LLM 变更）立即生效。
    """
    tenant_id = current_user["tenant_id"]
    try:
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if not tenant:
            raise HTTPException(status_code=404, detail="租户实体不存在")

        settings = dict(tenant.settings) if tenant.settings else {}

        # 增量更新：仅更新请求中提供的字段
        if req.temperature is not None:
            settings["temperature"] = float(req.temperature)
        if req.temperature_analyze is not None:
            settings["temperature_analyze"] = float(req.temperature_analyze)
        if req.temperature_suggest is not None:
            settings["temperature_suggest"] = float(req.temperature_suggest)
        if req.context_len is not None:
            settings["context_len"] = int(req.context_len)
        if req.max_limit is not None:
            settings["max_limit"] = int(req.max_limit)
        if req.timeout is not None:
            settings["timeout"] = int(req.timeout)
        if req.rbac_policies is not None:
            settings["rbac_policies"] = req.rbac_policies
        if req.saved_llms is not None:
            settings["saved_llms"] = req.saved_llms
            saved_ids = {str(item.get("id")) for item in req.saved_llms if isinstance(item, dict) and item.get("id")}
            if settings.get("planner_llm_id") and settings["planner_llm_id"] not in saved_ids:
                settings["planner_llm_id"] = ""
            if settings.get("preview_semantic_llm_id") and settings["preview_semantic_llm_id"] not in saved_ids:
                settings["preview_semantic_llm_id"] = ""
        if req.default_llm_id is not None:
            settings["default_llm_id"] = req.default_llm_id
        if req.planner_llm_id is not None:
            if current_user.get("role") not in {"admin", "platform_admin"}:
                raise HTTPException(status_code=403, detail="仅系统管理员可配置规划器模型")
            planner_llm_id = str(req.planner_llm_id or "").strip()
            available_ids = {
                str(item.get("id"))
                for item in settings.get("saved_llms", [])
                if isinstance(item, dict) and item.get("id")
            }
            if planner_llm_id and planner_llm_id not in available_ids:
                raise HTTPException(status_code=400, detail="规划器模型不在当前模型资产池中")
            settings["planner_llm_id"] = planner_llm_id
        if req.preview_semantic_llm_id is not None:
            if current_user.get("role") not in {"admin", "platform_admin"}:
                raise HTTPException(status_code=403, detail="仅系统管理员可配置样本语义模型")
            preview_semantic_llm_id = str(req.preview_semantic_llm_id or "").strip()
            available_ids = {
                str(item.get("id"))
                for item in settings.get("saved_llms", [])
                if isinstance(item, dict) and item.get("id")
            }
            if preview_semantic_llm_id and preview_semantic_llm_id not in available_ids:
                raise HTTPException(status_code=400, detail="样本语义模型不在当前模型资产池中")
            settings["preview_semantic_llm_id"] = preview_semantic_llm_id
        if req.rag_ddl_top_k is not None:
            if current_user.get("role") != "admin":
                raise HTTPException(status_code=403, detail="仅系统管理员可配置 DDL 召回数量")
            rag_ddl_top_k = int(req.rag_ddl_top_k)
            if not 1 <= rag_ddl_top_k <= 20:
                raise HTTPException(status_code=400, detail="DDL 召回数量必须在 1 到 20 之间")
            settings["rag_ddl_top_k"] = rag_ddl_top_k
        if req.rag_max_selected_sources is not None:
            if current_user.get("role") != "admin":
                raise HTTPException(status_code=403, detail="仅系统管理员可配置最大业务来源数")
            max_selected_sources = int(req.rag_max_selected_sources)
            if not 1 <= max_selected_sources <= 20:
                raise HTTPException(status_code=400, detail="最大业务来源数必须在 1 到 20 之间")
            settings["rag_max_selected_sources"] = max_selected_sources
        if req.rag_vector_max_distance is not None:
            if current_user.get("role") != "admin":
                raise HTTPException(status_code=403, detail="仅系统管理员可配置向量距离阈值")
            vector_max_distance = float(req.rag_vector_max_distance)
            if not 0.0 < vector_max_distance <= 4.0:
                raise HTTPException(status_code=400, detail="向量最大距离必须在 0 到 4 之间")
            settings["rag_vector_max_distance"] = vector_max_distance
        if req.rag_sql_min_relevance is not None:
            if current_user.get("role") != "admin":
                raise HTTPException(status_code=403, detail="仅系统管理员可配置 SQL 经验相关度阈值")
            sql_min_relevance = float(req.rag_sql_min_relevance)
            if not 0.0 <= sql_min_relevance <= 1.0:
                raise HTTPException(status_code=400, detail="SQL 经验最低相关度必须在 0 到 1 之间")
            settings["rag_sql_min_relevance"] = sql_min_relevance
        if req.analysis_source_preview_max_columns is not None:
            if current_user.get("role") != "admin":
                raise HTTPException(status_code=403, detail="仅系统管理员可配置来源预览字段数量")
            preview_max_columns = int(req.analysis_source_preview_max_columns)
            if not 1 <= preview_max_columns <= 30:
                raise HTTPException(status_code=400, detail="来源预览字段数量必须在 1 到 30 之间")
            settings["analysis_source_preview_max_columns"] = preview_max_columns

        analysis_flag_fields = (
            "analysis_run_enabled",
            "analysis_auto_reasoning",
            "analysis_adaptive_followup_enabled",
            "analysis_auto_report_enabled",
            "analysis_templates_enabled",
            "analysis_llm_sql_review_enabled",
            "analysis_source_preview_semantics_enabled",
        )
        provided_analysis_flags = {
            field: getattr(req, field)
            for field in analysis_flag_fields
            if getattr(req, field) is not None
        }
        if provided_analysis_flags:
            if current_user.get("role") != "admin":
                raise HTTPException(status_code=403, detail="仅系统管理员可调整可追溯分析开关")
            settings.update(provided_analysis_flags)

        tenant.settings = settings
        db.commit()

        # 设置变更后清除旧 VN 缓存并重新连接
        active_name = app_state.active_db_names.get(tenant_id)
        if tenant_id in app_state.vn_instances:
            del app_state.vn_instances[tenant_id]

        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if tenant and tenant.settings:
            default_source_id = tenant.settings.get("default_data_source_id")
            sources = tenant.settings.get("saved_data_sources", [])
            current_source = next((s for s in sources if s.get("id") == default_source_id), None)

            if current_source:
                _connect_with_source_config(current_source, tenant_id)

        return {"status": "success", "message": "系统全局配置已生效！"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"配置保存失败: {str(e)}")
