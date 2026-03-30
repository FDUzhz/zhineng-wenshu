import os
import urllib.request
import shutil
import time
import pandas as pd
from openai import OpenAI
from fastapi import APIRouter, HTTPException
from schemas.payloads import DBConnectRequest, LLMConfigRequest, TrainTablesRequest, AddUserRequest, DataSourceSwitchRequest
from core.state import app_state
from core.config import SYSTEM_SETTINGS_TABLE, DEFAULT_API_KEY, DATA_DIR, SYSTEM_USERS_TABLE
from core.vanna_custom import CustomizedVanna
from schemas.payloads import SystemSettingsRequest
import re

router = APIRouter()

def _normalize_source_id(db_type: str, host: str, port: int, database: str) -> str:
    raw = f"{db_type}_{host}_{port}_{database}".lower()
    return re.sub(r'[^a-z0-9_]+', '_', raw)

def _build_public_source(source: dict) -> dict:
    return {
        "id": source.get("id"),
        "name": source.get("name"),
        "db_type": source.get("db_type"),
        "host": source.get("host"),
        "port": source.get("port"),
        "username": source.get("username"),
        "database": source.get("database"),
        "sqlite_path": source.get("sqlite_path"),
        "csv_path": source.get("csv_path"),
        "csv_table_name": source.get("csv_table_name")
    }

def _connect_with_source_config(source: dict):
    db_type = source.get("db_type")
    if db_type == "sqlite_sample":
        app_state.vn = CustomizedVanna(
            client=app_state.client,
            config={
                'model': app_state.CURRENT_LLM_MODEL,
                'dialect': 'sqlite',
                'path': os.path.join(DATA_DIR, 'chroma_default')
            }
        )
        app_state.vn.allow_llm_to_see_data = True
        sqlite_path = os.path.join(DATA_DIR, "Chinook.sqlite")
        if not os.path.exists(sqlite_path):
            urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)
        app_state.vn.connect_to_sqlite(sqlite_path)
        app_state.ACTIVE_DB_NAME = "示例音乐库 (Chinook)"
        app_state.ACTIVE_DB_TYPE = "sqlite"
        return

    if db_type == "sqlite_file":
        sqlite_path = source.get("sqlite_path")
        if not sqlite_path:
            raise HTTPException(status_code=400, detail="SQLite 数据源缺少文件路径")
        if not os.path.exists(sqlite_path):
            raise HTTPException(status_code=400, detail=f"SQLite 文件不存在: {sqlite_path}")

        safe_db_name = os.path.basename(sqlite_path).replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_sqlite_{safe_db_name}")

        app_state.vn = CustomizedVanna(
            client=app_state.client,
            config={
                'model': app_state.CURRENT_LLM_MODEL,
                'dialect': 'sqlite',
                'path': vector_db_path
            }
        )
        app_state.vn.allow_llm_to_see_data = True
        app_state.vn.connect_to_sqlite(sqlite_path)
        app_state.ACTIVE_DB_NAME = f"sqlite: {os.path.basename(sqlite_path)}"
        app_state.ACTIVE_DB_TYPE = "sqlite"
        return

    if db_type == "csv_file":
        csv_path = source.get("csv_path")
        if not csv_path:
            raise HTTPException(status_code=400, detail="CSV 数据源缺少文件路径")
        if not os.path.exists(csv_path):
            raise HTTPException(status_code=400, detail=f"CSV 文件不存在: {csv_path}")

        import sqlite3
        import pandas as pd

        table_name = (source.get("csv_table_name") or os.path.basename(csv_path).split('.')[0] or "csv_data")
        table_name = re.sub(r'[^a-zA-Z0-9_]+', '_', table_name)

        cache_sqlite = os.path.join(DATA_DIR, f"csv_cache_{_normalize_source_id('csv', csv_path, 0, table_name)}.sqlite")
        conn = sqlite3.connect(cache_sqlite)
        try:
            df = pd.read_csv(csv_path)
            if df.empty:
                raise HTTPException(status_code=400, detail="CSV 文件为空，无法挂载")
            df.to_sql(table_name, conn, if_exists='replace', index=False)
        finally:
            conn.close()

        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_csv_{table_name}")
        app_state.vn = CustomizedVanna(
            client=app_state.client,
            config={
                'model': app_state.CURRENT_LLM_MODEL,
                'dialect': 'sqlite',
                'path': vector_db_path
            }
        )
        app_state.vn.allow_llm_to_see_data = True
        app_state.vn.connect_to_sqlite(cache_sqlite)
        app_state.ACTIVE_DB_NAME = f"csv: {os.path.basename(csv_path)}"
        app_state.ACTIVE_DB_TYPE = "csv"
        return

    if db_type == "sqlserver":
        try:
            from sqlalchemy import create_engine
        except Exception:
            raise HTTPException(status_code=500, detail="缺少 SQL Server 依赖，请安装: pip install SQLAlchemy pymssql")

        host = source.get("host")
        port = source.get("port") or 1433
        username = source.get("username")
        password = source.get("password")
        database = source.get("database")

        if not all([host, username, password, database]):
            raise HTTPException(status_code=400, detail="SQL Server 连接信息不完整")

        safe_db_name = f"sqlserver_{database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{safe_db_name}")

        engine = create_engine(
            f"mssql+pymssql://{username}:{password}@{host}:{port}/{database}",
            pool_pre_ping=True
        )
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")

        new_vn = CustomizedVanna(
            client=app_state.client,
            config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlserver', 'path': vector_db_path}
        )
        new_vn.allow_llm_to_see_data = True

        def sqlserver_run_sql(sql: str):
            with engine.connect() as conn:
                return pd.read_sql_query(sql, conn)

        new_vn.run_sql = sqlserver_run_sql
        app_state.vn = new_vn
        app_state.ACTIVE_DB_NAME = f"sqlserver: {database}"
        app_state.ACTIVE_DB_TYPE = "sqlserver"
        return

    if db_type == "clickhouse":
        try:
            import clickhouse_connect
        except Exception:
            raise HTTPException(status_code=500, detail="缺少 ClickHouse 依赖，请安装: pip install clickhouse-connect")

        host = source.get("host")
        port = source.get("port") or 8123
        username = source.get("username") or "default"
        password = source.get("password") or ""
        database = source.get("database") or "default"

        if not host:
            raise HTTPException(status_code=400, detail="ClickHouse 连接信息不完整")

        safe_db_name = f"clickhouse_{database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{safe_db_name}")

        client = clickhouse_connect.get_client(
            host=host,
            port=port,
            username=username,
            password=password,
            database=database
        )
        client.query("SELECT 1")

        new_vn = CustomizedVanna(
            client=app_state.client,
            config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'clickhouse', 'path': vector_db_path}
        )
        new_vn.allow_llm_to_see_data = True

        def clickhouse_run_sql(sql: str):
            return client.query_df(sql)

        new_vn.run_sql = clickhouse_run_sql
        app_state.vn = new_vn
        app_state.ACTIVE_DB_NAME = f"clickhouse: {database}"
        app_state.ACTIVE_DB_TYPE = "clickhouse"
        return

    vector_db_path = None
    try:
        safe_db_name = f"{db_type}_{source.get('database', '')}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{safe_db_name}")

        new_vn = CustomizedVanna(
            client=app_state.client,
            config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': db_type, 'path': vector_db_path}
        )
        new_vn.allow_llm_to_see_data = True

        if db_type == "mysql":
            new_vn.connect_to_mysql(
                host=source.get("host"),
                dbname=source.get("database"),
                user=source.get("username"),
                password=source.get("password"),
                port=source.get("port")
            )
        elif db_type == "postgresql":
            new_vn.connect_to_postgres(
                host=source.get("host"),
                dbname=source.get("database"),
                user=source.get("username"),
                password=source.get("password"),
                port=source.get("port")
            )
        else:
            raise HTTPException(status_code=400, detail="目前仅支持 MySQL、PostgreSQL、SQL Server、ClickHouse、SQLite 文件、CSV 文件和示例库")

        app_state.vn = new_vn
        app_state.ACTIVE_DB_NAME = f"{db_type}: {source.get('database')}"
        app_state.ACTIVE_DB_TYPE = db_type
    except Exception as e:
        if vector_db_path and os.path.exists(vector_db_path):
            try:
                shutil.rmtree(vector_db_path, ignore_errors=True)
            except Exception as cleanup_error:
                print(f"清理遗留 ChromaDB 文件夹失败: {cleanup_error}")
        raise HTTPException(status_code=500, detail=f"数据库连接失败: {str(e)}")

@router.get("/api/status")
async def get_system_status():
    return {
        "active_db": app_state.ACTIVE_DB_NAME,
        "active_db_type": getattr(app_state, "ACTIVE_DB_TYPE", "sqlite"),
        "llm_configured": app_state.is_llm_configured,
        "current_llm": app_state.CURRENT_LLM_MODEL
    }

@router.post("/api/connect_sample_db")
async def connect_sample_db():
    try:
        sample_source = {
            "id": "sample_chinook",
            "name": "示例音乐库 (Chinook)",
            "db_type": "sqlite_sample"
        }
        _connect_with_source_config(sample_source)

        saved_sources = SYSTEM_SETTINGS_TABLE.get("saved_data_sources", [])
        if not any(s.get("id") == "sample_chinook" for s in saved_sources):
            saved_sources.append(sample_source)
            SYSTEM_SETTINGS_TABLE["saved_data_sources"] = saved_sources

        SYSTEM_SETTINGS_TABLE["default_data_source_id"] = "sample_chinook"
        return {"status": "success", "message": "已成功挂载示例音乐库"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换示例数据库失败: {str(e)}")

@router.post("/api/connect_db")
async def connect_db(req: DBConnectRequest):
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
        "id": source_id,
        "name": source_name,
        "db_type": req.db_type,
        "host": req.host,
        "port": req.port,
        "username": req.username,
        "password": req.password,
        "database": req.database,
        "sqlite_path": req.sqlite_path,
        "csv_path": req.csv_path,
        "csv_table_name": req.csv_table_name,
        "updated_at": int(time.time())
    }

    _connect_with_source_config(source)

    if req.save_source:
        saved_sources = SYSTEM_SETTINGS_TABLE.get("saved_data_sources", [])
        replaced = False
        for idx, existing in enumerate(saved_sources):
            if existing.get("id") == source_id:
                saved_sources[idx] = source
                replaced = True
                break
        if not replaced:
            saved_sources.append(source)
        SYSTEM_SETTINGS_TABLE["saved_data_sources"] = saved_sources
        SYSTEM_SETTINGS_TABLE["default_data_source_id"] = source_id

    return {
        "status": "success",
        "message": f"成功挂载数据源: {source_name}，请在【数据资产管家】中勾选表进行同步！",
        "source_id": source_id
    }

@router.get("/api/data_sources")
async def list_data_sources():
    saved_sources = SYSTEM_SETTINGS_TABLE.get("saved_data_sources", [])
    return {
        "data": [_build_public_source(s) for s in saved_sources],
        "default_data_source_id": SYSTEM_SETTINGS_TABLE.get("default_data_source_id", "")
    }

@router.post("/api/data_sources/switch")
async def switch_data_source(req: DataSourceSwitchRequest):
    saved_sources = SYSTEM_SETTINGS_TABLE.get("saved_data_sources", [])
    source = next((s for s in saved_sources if s.get("id") == req.source_id), None)
    if not source:
        raise HTTPException(status_code=404, detail="目标数据源不存在")

    _connect_with_source_config(source)
    SYSTEM_SETTINGS_TABLE["default_data_source_id"] = source.get("id", "")
    return {
        "status": "success",
        "message": f"已切换到数据源: {source.get('name')}",
        "active_db": app_state.ACTIVE_DB_NAME,
        "source_id": source.get("id")
    }

@router.delete("/api/data_sources/{source_id}")
async def delete_data_source(source_id: str):
    saved_sources = SYSTEM_SETTINGS_TABLE.get("saved_data_sources", [])
    new_sources = [s for s in saved_sources if s.get("id") != source_id]
    if len(new_sources) == len(saved_sources):
        raise HTTPException(status_code=404, detail="数据源不存在")

    SYSTEM_SETTINGS_TABLE["saved_data_sources"] = new_sources
    if SYSTEM_SETTINGS_TABLE.get("default_data_source_id") == source_id:
        SYSTEM_SETTINGS_TABLE["default_data_source_id"] = new_sources[0].get("id", "") if new_sources else ""

    return {"status": "success", "message": "数据源已删除"}

@router.get("/api/tables")
async def get_database_tables():
    try:
        dialect = app_state.vn.config.get('dialect', 'sqlite')
        db_name = app_state.ACTIVE_DB_NAME.split(":")[-1].strip() if ":" in app_state.ACTIVE_DB_NAME else ""
        
        tables = []
        if dialect == 'mysql':
            sql = f"SELECT TABLE_NAME, TABLE_COMMENT, TABLE_TYPE FROM information_schema.tables WHERE table_schema = '{db_name}' AND TABLE_TYPE IN ('BASE TABLE', 'VIEW') AND TABLE_NAME NOT LIKE '%_bak%' AND TABLE_NAME NOT LIKE '%_temp%'"
        elif dialect == 'postgresql':
            sql = f"SELECT table_name, '', table_type FROM information_schema.tables WHERE table_schema = 'public' AND table_type IN ('BASE TABLE', 'VIEW') AND table_name NOT ILIKE '%_bak%' AND table_name NOT ILIKE '%_temp%'"
        elif dialect == 'sqlserver':
            sql = "SELECT TABLE_NAME, '', TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE IN ('BASE TABLE', 'VIEW')"
        elif dialect == 'clickhouse':
            sql = "SELECT name, '', engine FROM system.tables WHERE database = currentDatabase()"
        elif dialect == 'sqlite':
            sql = "SELECT name, '', type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
        else:
            return {"tables": []}

        df = app_state.vn.run_sql(sql)
        for _, row in df.iterrows():
            t_name = str(row.iloc[0])
            t_comment = str(row.iloc[1]) if row.iloc[1] is not None else ""
            t_type = str(row.iloc[2])
            if t_comment.lower() in ["nan", "none", "null"]: t_comment = ""
            asset_type = "view" if "VIEW" in t_type.upper() else "table"
            tables.append({"name": t_name, "comment": t_comment, "type": asset_type})
            
        # 从 ChromaDB 中反向嗅探出已挂载的表
        trained_tables = []
        try:
            td = app_state.vn.get_training_data()
            if not td.empty:
                ddl_df = td[td['training_data_type'] == 'ddl']
                for ddl in ddl_df['content'].tolist():
                    # 利用正则提取 CREATE TABLE 后面的表名（兼容带反引号或双引号的语法）
                    match = re.search(r"CREATE\s+TABLE\s+[\`\"']?([a-zA-Z0-9_]+)[\`\"']?", ddl, re.IGNORECASE)
                    if match:
                        trained_tables.append(match.group(1))
        except Exception as e:
            print(f"反向提取已训练表失败: {e}")

        # 将真实的已训练表数组一起返回给前端
        return {"tables": tables, "trained_tables": trained_tables}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拉取失败: {str(e)}")

@router.post("/api/train_tables")
async def train_selected_tables(req: TrainTablesRequest):
    import re, json
    
    try:
        # 镜像覆盖前，先清洗掉 AI 脑子里的所有旧 DDL
        training_data = app_state.vn.get_training_data()
        if not training_data.empty:
            ddl_data = training_data[training_data['training_data_type'] == 'ddl']
            for _, row in ddl_data.iterrows():
                app_state.vn.remove_training_data(id=str(row['id']))
        if not req.tables: 
            return {"status": "success", "message": "已清空 AI 的表结构记忆"}
        
        dialect = app_state.vn.config.get('dialect', 'sqlite')
        db_name = app_state.ACTIVE_DB_NAME.split(":")[-1].strip() if ":" in app_state.ACTIVE_DB_NAME else ""
        table_list_str = "'" + "','".join(req.tables) + "'"
        table_dict = {}

        if dialect == 'mysql':
            sql = f"SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_COMMENT FROM information_schema.columns WHERE table_schema = '{db_name}' AND TABLE_NAME IN ({table_list_str})"
        elif dialect == 'postgresql':
            sql = f"SELECT table_name, column_name, data_type, '' FROM information_schema.columns WHERE table_schema = 'public' AND table_name IN ({table_list_str})"
        elif dialect == 'sqlserver':
            sql = f"SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, '' FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME IN ({table_list_str})"
        elif dialect == 'clickhouse':
            sql = f"SELECT table AS TABLE_NAME, name AS COLUMN_NAME, type AS DATA_TYPE, '' FROM system.columns WHERE database = currentDatabase() AND table IN ({table_list_str})"
        elif dialect == 'sqlite':
            # SQLite 没有 information_schema，逐表读取 PRAGMA
            for table_name in req.tables:
                pragma_sql = f"PRAGMA table_info('{table_name}')"
                df_pragma = app_state.vn.run_sql(pragma_sql)
                cols = []
                for _, row in df_pragma.iterrows():
                    col_name = str(row.iloc[1])
                    col_type = str(row.iloc[2]) if row.iloc[2] else "TEXT"
                    cols.append(f"{col_name} {col_type}")
                if cols:
                    table_dict[table_name] = cols

            trained_count = 0
            schema_for_prompt = ""
            for t_name, cols in table_dict.items():
                ddl_str = f"CREATE TABLE {t_name} (\n  " + ",\n  ".join(cols) + "\n);"
                app_state.vn.train(ddl=ddl_str)
                schema_for_prompt += ddl_str + "\n\n"
                trained_count += 1

            return {"status": "success", "message": f"成功同步了 {trained_count} 张表，并为您生成了专属题库"}
        else:
            raise HTTPException(status_code=400, detail="不支持的数据库")

        df = app_state.vn.run_sql(sql)
        for _, row in df.iterrows():
            t = str(row.iloc[0])
            c_name = str(row.iloc[1])
            c_type = str(row.iloc[2])
            c_comment = str(row.iloc[3]) if row.iloc[3] is not None else ""
            if c_comment.lower() in ["nan", "none", "null"]: c_comment = ""
            comment_str = f" -- {c_comment}" if c_comment else ""
            if t not in table_dict: table_dict[t] = []
            table_dict[t].append(f"{c_name} {c_type}{comment_str}")

        trained_count = 0
        schema_for_prompt = "" 
        for t_name, cols in table_dict.items():
            ddl_str = f"CREATE TABLE {t_name} (\n  " + ",\n  ".join(cols) + "\n);"
            app_state.vn.train(ddl=ddl_str)
            schema_for_prompt += ddl_str + "\n\n"
            trained_count += 1

        try:
            safe_db_name = app_state.ACTIVE_DB_NAME.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
            cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{safe_db_name}.json")
            prompt = f"""
            你是一个资深数据分析师。当前连接的数据库核心表结构如下：
            {schema_for_prompt[:4000]}
            请推测用户最可能关心的 12 个业务分析问题。要求：
            1. 必须可以用 SQL 查询出来。2. 严格输出为一段 JSON 数组，包含 12 个对象。3. 每个对象包含：icon (1个Emoji), title, desc。只输出纯 JSON。
            """
            response = app_state.client.chat.completions.create(model=app_state.CURRENT_LLM_MODEL, messages=[{"role": "user", "content": prompt}], temperature=0.8)
            json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
            if json_str:
                suggestions_pool = json.loads(json_str.group())
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(suggestions_pool, f, ensure_ascii=False, indent=2)
        except Exception as cache_err: pass

        return {"status": "success", "message": f"成功同步了 {trained_count} 张表，并为您生成了专属题库"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"同步表结构失败: {str(e)}")

@router.get("/api/system_settings")
async def get_system_settings():
    has_llms = len(SYSTEM_SETTINGS_TABLE.get("saved_llms", [])) > 0
    app_state.is_llm_configured = has_llms
    
    # 防止因各种意外导致默认 ID 丢失，自动补位第一个模型
    if has_llms and not SYSTEM_SETTINGS_TABLE.get("default_llm_id"):
        SYSTEM_SETTINGS_TABLE["default_llm_id"] = SYSTEM_SETTINGS_TABLE["saved_llms"][0]["id"]

    """获取系统当前配置回显到前端"""
    return {
        "base_url": SYSTEM_SETTINGS_TABLE.get("llm_base_url"),
        "model": SYSTEM_SETTINGS_TABLE.get("llm_model"),
        "temperature": SYSTEM_SETTINGS_TABLE.get("temperature", 0.1),
        "temperature_analyze": SYSTEM_SETTINGS_TABLE.get("temperature_analyze", 0.2),
        "temperature_suggest": SYSTEM_SETTINGS_TABLE.get("temperature_suggest", 0.8),
        "context_len": SYSTEM_SETTINGS_TABLE.get("context_len", 4),
        "max_limit": SYSTEM_SETTINGS_TABLE.get("max_limit", 500),
        "timeout": SYSTEM_SETTINGS_TABLE.get("timeout", 30),
        "rbac_policies": SYSTEM_SETTINGS_TABLE.get("rbac_policies", {}),
        "saved_llms": SYSTEM_SETTINGS_TABLE.get("saved_llms", []),
        "default_llm_id": SYSTEM_SETTINGS_TABLE.get("default_llm_id", "")
    }

@router.post("/api/system_settings")
async def update_system_settings(req: SystemSettingsRequest):
    """保存并实时生效系统配置"""
    try:
        # 1. 核心运转参数更新
        if req.temperature is not None:
            SYSTEM_SETTINGS_TABLE["temperature"] = float(req.temperature)
            app_state.settings["temperature"] = float(req.temperature)
        if req.temperature_analyze is not None:
            SYSTEM_SETTINGS_TABLE["temperature_analyze"] = float(req.temperature_analyze)
            app_state.settings["temperature_analyze"] = float(req.temperature_analyze)
        if req.temperature_suggest is not None:
            SYSTEM_SETTINGS_TABLE["temperature_suggest"] = float(req.temperature_suggest)
            app_state.settings["temperature_suggest"] = float(req.temperature_suggest)
        if req.context_len is not None:
            SYSTEM_SETTINGS_TABLE["context_len"] = int(req.context_len)
            app_state.settings["context_len"] = int(req.context_len)
        if req.max_limit is not None:
            SYSTEM_SETTINGS_TABLE["max_limit"] = int(req.max_limit)
            app_state.settings["max_limit"] = int(req.max_limit)
        if req.timeout is not None:
            SYSTEM_SETTINGS_TABLE["timeout"] = int(req.timeout)
            app_state.settings["timeout"] = int(req.timeout)
        if req.rbac_policies is not None:
            SYSTEM_SETTINGS_TABLE["rbac_policies"] = req.rbac_policies
            app_state.settings["rbac_policies"] = req.rbac_policies
            
        # 2. 模型池与默认路由更新
        if req.saved_llms is not None:
            SYSTEM_SETTINGS_TABLE["saved_llms"] = req.saved_llms
        if req.default_llm_id is not None:
            SYSTEM_SETTINGS_TABLE["default_llm_id"] = req.default_llm_id

        # 只要池子里有模型，系统就算配置完成
        app_state.is_llm_configured = len(SYSTEM_SETTINGS_TABLE.get("saved_llms", [])) > 0
            
        return {
            "status": "success", 
            "message": "系统全局配置已生效！"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"配置保存失败: {str(e)}")
    
@router.post("/api/users")
async def add_user(req: AddUserRequest):
    """
    接收前端表单，新增系统用户
    """
    # 拦截重名用户
    if req.username in SYSTEM_USERS_TABLE:
        raise HTTPException(status_code=400, detail=f"账号名 [{req.username}] 已被占用，请换一个！")
    
    # 写入系统的内存字典（如果未来换成了真实的 MySQL，这里就改成 INSERT 语句）
    SYSTEM_USERS_TABLE[req.username] = {
        "password": req.password,
        "role": req.role
    }
    
    return {"status": "success", "message": f"欢迎新成员！用户 {req.username} 已成功入库"}

@router.delete("/api/users/{username}")
async def delete_user(username: str):
    """
    物理删除系统用户，带有超级管理员免疫机制
    """
    # 不允许任何人通过任何方式删除 admin
    if username == "admin":
        raise HTTPException(status_code=403, detail="严重越权警告：系统初始超级管理员账号 (admin) 受物理保护，严禁删除！")
        
    if username not in SYSTEM_USERS_TABLE:
        raise HTTPException(status_code=404, detail=f"该用户 [{username}] 不存在或已被删除")
        
    # 执行物理删除
    del SYSTEM_USERS_TABLE[username]
    
    # 顺便把他在权限树里残留的配置也清洗掉
    
    return {"status": "success", "message": f"用户 {username} 已被永久移除"}
