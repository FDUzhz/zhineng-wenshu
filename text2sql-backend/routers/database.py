import os
import urllib.request
import shutil
import time
import pandas as pd
import re
import json
from openai import OpenAI
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session

from schemas.payloads import DBConnectRequest, TrainTablesRequest, DataSourceSwitchRequest, SystemSettingsRequest
from core.state import app_state
from core.vanna_custom import CustomizedVanna, normalize_customer_id
from core.security import get_current_user

# 💡 引入数据库引擎
from core.db import get_db
from core.models import Tenant
from core.config import get_default_tenant_settings, DATA_DIR

router = APIRouter()

if not hasattr(app_state, 'active_db_names'):
    app_state.active_db_names = {}
if not hasattr(app_state, 'active_db_types'):
    app_state.active_db_types = {}

def _normalize_source_id(db_type: str, host: str, port: int, database: str) -> str:
    raw = f"{db_type}_{host}_{port}_{database}".lower()
    return re.sub(r'[^a-z0-9_]+', '_', raw)

def _build_public_source(source: dict) -> dict:
    return {
        "id": source.get("id"), "name": source.get("name"), "db_type": source.get("db_type"),
        "host": source.get("host"), "port": source.get("port"), "username": source.get("username"),
        "database": source.get("database"), "sqlite_path": source.get("sqlite_path"),
        "csv_path": source.get("csv_path"), "csv_table_name": source.get("csv_table_name")
    }

def _connect_with_source_config(source: dict, tenant_id: str):
    db_type = source.get("db_type")
    
    if db_type == "sqlite_sample":
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlite', 'path': os.path.join(DATA_DIR, f'chroma_{tenant_id}_sample')})
        tenant_vn.allow_llm_to_see_data = True
        sqlite_path = os.path.join(DATA_DIR, "Chinook.sqlite")
        if not os.path.exists(sqlite_path): urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)
        tenant_vn.connect_to_sqlite(sqlite_path)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = "示例音乐库 (Chinook)"
        app_state.active_db_types[tenant_id] = "sqlite"
        return

    if db_type == "sqlite_file":
        sqlite_path = source.get("sqlite_path")
        if not sqlite_path or not os.path.exists(sqlite_path): raise HTTPException(status_code=400, detail=f"SQLite 文件不存在: {sqlite_path}")
        safe_db_name = os.path.basename(sqlite_path).replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_sqlite_{safe_db_name}") 
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlite', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        tenant_vn.connect_to_sqlite(sqlite_path)
        app_state.vn_instances[tenant_id] = tenant_vn 
        app_state.active_db_names[tenant_id] = f"sqlite: {os.path.basename(sqlite_path)}"
        app_state.active_db_types[tenant_id] = "sqlite"
        return

    if db_type == "csv_file":
        csv_path = source.get("csv_path")
        if not csv_path or not os.path.exists(csv_path): raise HTTPException(status_code=400, detail=f"CSV 文件不存在: {csv_path}")
        import sqlite3
        table_name = re.sub(r'[^a-zA-Z0-9_]+', '_', (source.get("csv_table_name") or os.path.basename(csv_path).split('.')[0] or "csv_data"))
        cache_sqlite = os.path.join(DATA_DIR, f"csv_cache_{_normalize_source_id('csv', csv_path, 0, table_name)}.sqlite")
        conn = sqlite3.connect(cache_sqlite)
        try:
            df = pd.read_csv(csv_path)
            if df.empty: raise HTTPException(status_code=400, detail="CSV 文件为空，无法挂载")
            df.to_sql(table_name, conn, if_exists='replace', index=False)
        finally:
            conn.close()
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_csv_{table_name}") 
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlite', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        tenant_vn.connect_to_sqlite(cache_sqlite)
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"csv: {os.path.basename(csv_path)}"
        app_state.active_db_types[tenant_id] = "csv"
        return

    if db_type == "sqlserver":
        try: from sqlalchemy import create_engine
        except Exception: raise HTTPException(status_code=500, detail="缺少 SQL Server 依赖")
        host, port, username, password, database = source.get("host"), source.get("port") or 1433, source.get("username"), source.get("password"), source.get("database")
        safe_db_name = f"sqlserver_{database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_{safe_db_name}") 
        engine = create_engine(f"mssql+pymssql://{username}:{password}@{host}:{port}/{database}", pool_pre_ping=True)
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'sqlserver', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        def sqlserver_run_sql(sql: str):
            with engine.connect() as conn: return pd.read_sql_query(sql, conn)
        tenant_vn.run_sql = sqlserver_run_sql
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"sqlserver: {database}"
        app_state.active_db_types[tenant_id] = "sqlserver"
        return

    if db_type == "clickhouse":
        try: import clickhouse_connect
        except Exception: raise HTTPException(status_code=500, detail="缺少 ClickHouse 依赖")
        host, port, username, password, database = source.get("host"), source.get("port") or 8123, source.get("username") or "default", source.get("password") or "", source.get("database") or "default"
        safe_db_name = f"clickhouse_{database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_{safe_db_name}") 
        client = clickhouse_connect.get_client(host=host, port=port, username=username, password=password, database=database)
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': 'clickhouse', 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        def clickhouse_run_sql(sql: str): return client.query_df(sql)
        tenant_vn.run_sql = clickhouse_run_sql
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"clickhouse: {database}"
        app_state.active_db_types[tenant_id] = "clickhouse"
        return

    vector_db_path = None
    try:
        safe_db_name = f"{db_type}_{source.get('database', '')}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{tenant_id}_{safe_db_name}") 
        tenant_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': db_type, 'path': vector_db_path})
        tenant_vn.allow_llm_to_see_data = True
        if db_type == "mysql":
            tenant_vn.connect_to_mysql(host=source.get("host"), dbname=source.get("database"), user=source.get("username"), password=source.get("password"), port=source.get("port"))
        elif db_type == "postgresql":
            tenant_vn.connect_to_postgres(host=source.get("host"), dbname=source.get("database"), user=source.get("username"), password=source.get("password"), port=source.get("port"))
        else:
            raise HTTPException(status_code=400, detail="不支持的数据库")
        app_state.vn_instances[tenant_id] = tenant_vn
        app_state.active_db_names[tenant_id] = f"{db_type}: {source.get('database')}"
        app_state.active_db_types[tenant_id] = db_type
    except HTTPException:
        # 保留业务层显式抛出的状态码（如 400 参数错误），避免被统一包装成 500
        raise
    except Exception as e:
        if vector_db_path and os.path.exists(vector_db_path):
            shutil.rmtree(vector_db_path, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"数据库连接失败: {str(e)}")


@router.get("/api/status")
async def get_system_status(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    
    settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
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
    tenant_id = current_user["tenant_id"]
    try:
        sample_source = {"id": "sample_chinook", "name": "示例音乐库 (Chinook)", "db_type": "sqlite_sample"}
        _connect_with_source_config(sample_source, tenant_id)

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
        
        return {"status": "success", "message": "已成功挂载示例音乐库"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换示例数据库失败: {str(e)}")

@router.post("/api/connect_db")
async def connect_db(req: DBConnectRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    if req.db_type == "sqlite_file":
        if not req.sqlite_path: raise HTTPException(status_code=400, detail="请选择 SQLite 文件路径")
        source_id = _normalize_source_id(req.db_type, req.sqlite_path, 0, os.path.basename(req.sqlite_path))
        source_name = req.source_name or f"SQLite - {os.path.basename(req.sqlite_path)}"
    elif req.db_type == "csv_file":
        if not req.csv_path: raise HTTPException(status_code=400, detail="请选择 CSV 文件路径")
        table_name = req.csv_table_name or os.path.basename(req.csv_path).split('.')[0] or "csv_data"
        source_id = _normalize_source_id(req.db_type, req.csv_path, 0, table_name)
        source_name = req.source_name or f"CSV - {os.path.basename(req.csv_path)}"
    else:
        if not req.host or not req.port or not req.username or not req.database: raise HTTPException(status_code=400, detail="请完整填写数据库连接信息")
        source_id = _normalize_source_id(req.db_type, req.host, req.port, req.database)
        source_name = req.source_name or f"{req.db_type.upper()} - {req.database}@{req.host}:{req.port}"

    source = {"id": source_id, "name": source_name, "db_type": req.db_type, "host": req.host, "port": req.port, "username": req.username, "password": req.password, "database": req.database, "sqlite_path": req.sqlite_path, "csv_path": req.csv_path, "csv_table_name": req.csv_table_name, "updated_at": int(time.time())}

    _connect_with_source_config(source, tenant_id)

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

    return {"status": "success", "message": f"成功挂载数据源: {source_name}", "source_id": source_id}

@router.get("/api/data_sources")
async def list_data_sources(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    settings = tenant.settings if tenant and tenant.settings else {}
    
    saved_sources = settings.get("saved_data_sources", [])
    return {
        "data": [_build_public_source(s) for s in saved_sources],
        "default_data_source_id": settings.get("default_data_source_id", "")
    }

@router.post("/api/data_sources/switch")
async def switch_data_source(req: DataSourceSwitchRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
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
    
    return {"status": "success", "message": f"已切换到数据源: {source.get('name')}", "active_db": app_state.active_db_names.get(tenant_id, ""), "source_id": source.get("id")}

@router.delete("/api/data_sources/{source_id}")
async def delete_data_source(source_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    
    if not tenant:
        raise HTTPException(status_code=404, detail="当前企业租户不存在")
    
    settings = dict(tenant.settings) if tenant and tenant.settings else {}
    
    saved_sources = settings.get("saved_data_sources", [])
    new_sources = [s for s in saved_sources if s.get("id") != source_id]
    if len(new_sources) == len(saved_sources):
        raise HTTPException(status_code=404, detail="数据源不存在")

    settings["saved_data_sources"] = new_sources
    if settings.get("default_data_source_id") == source_id:
        settings["default_data_source_id"] = new_sources[0].get("id", "") if new_sources else ""

    tenant.settings = settings
    db.commit()
    
    return {"status": "success", "message": "数据源已删除"}

@router.get("/api/tables")
async def get_database_tables(current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    try:
        tenant_vn = app_state.get_vn(tenant_id)
        dialect = tenant_vn.config.get('dialect', 'sqlite')
        active_db_name = app_state.active_db_names.get(tenant_id, "")
        db_name = active_db_name.split(":")[-1].strip() if ":" in active_db_name else ""
        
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

        df = tenant_vn.run_sql(sql)
        for _, row in df.iterrows():
            t_name, t_comment, t_type = str(row.iloc[0]), str(row.iloc[1]) if row.iloc[1] else "", str(row.iloc[2])
            if t_comment.lower() in ["nan", "none", "null"]: t_comment = ""
            tables.append({"name": t_name, "comment": t_comment, "type": "view" if "VIEW" in t_type.upper() else "table"})
            
        trained_tables = []
        try:
            td = tenant_vn.get_training_data()
            if td is not None and not td.empty:
                if 'training_data_type' in td.columns:
                    ddl_df = td[td['training_data_type'] == 'ddl']
                    for ddl in ddl_df['content'].tolist():
                        # 放宽正则，允许匹配带点、横杠甚至中文的表/视图名
                        match = re.search(r"CREATE\s+TABLE\s+[\`\"'\[]?([^\s\(\)\`\"'\]]+)", ddl, re.IGNORECASE)
                        if match:
                            trained_tables.append(match.group(1))
        except Exception as e:
            pass

        return {"tables": tables, "trained_tables": trained_tables}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拉取失败: {str(e)}")


# 训练接口
@router.post("/api/train_tables")
async def train_selected_tables(req: TrainTablesRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    try:
        tenant_vn = app_state.get_vn(tenant_id) 
        
        # --- 1. 从数据库读取该企业真实的 LLM 配置，并注入大脑！ ---
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if not tenant:
            raise HTTPException(status_code=404, detail="租户不存在，请重新登录")
            
        settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
        saved_llms = settings.get("saved_llms", [])
        default_id = settings.get("default_llm_id", "")
        
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
        if not target_llm and saved_llms:
            target_llm = saved_llms[0]
            
        if not target_llm:
            raise HTTPException(status_code=400, detail="未检测到大模型配置，请先在中央控制台添加模型！")
            
        real_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        tenant_vn.client = real_client
        tenant_vn.config['model'] = target_llm["model"]
        
        # 💡 注入数据隔离条件
        normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
        if normalized_customer_id:
            tenant_vn.config['isolation_customer_id'] = normalized_customer_id
            tenant_vn.isolation_customer_id = normalized_customer_id
            tenant_vn.config['isolation_field_name'] = 'CustomerId'
            tenant_vn.isolation_field_name = 'CustomerId'

        # --- 清理历史记忆 ---
        training_data = tenant_vn.get_training_data()
        if training_data is not None and not training_data.empty:
            if 'training_data_type' in training_data.columns:
                ddl_df = training_data[training_data['training_data_type'] == 'ddl']
                for _, row in ddl_df.iterrows():
                    tenant_vn.remove_training_data(id=str(row['id']))
                    
        if not req.tables: 
            return {"status": "success", "message": "已清空 AI 的表结构记忆"}
        
        dialect = tenant_vn.config.get('dialect', 'sqlite')
        active_db_name = app_state.active_db_names.get(tenant_id, "")
        db_name = active_db_name.split(":")[-1].strip() if ":" in active_db_name else ""
        table_list_str = "'" + "','".join(req.tables) + "'"
        table_dict = {}

        # --- 2. 修复 SQLite 的 Bug (移除提前 return) ---
        if dialect == 'sqlite':
            for table_name in req.tables:
                df_pragma = tenant_vn.run_sql(f"PRAGMA table_info('{table_name}')")
                cols = []
                for _, row in df_pragma.iterrows():
                    col_name = str(row.iloc[1])
                    raw_type = str(row.iloc[2])
                    col_type = raw_type if raw_type and raw_type.lower() not in ["nan", "none", "null"] else "TEXT"
                    cols.append(f"{col_name} {col_type}")
                if cols: 
                    table_dict[table_name] = cols
        else:
            if dialect == 'mysql':
                sql = f"SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_COMMENT FROM information_schema.columns WHERE table_schema = '{db_name}' AND TABLE_NAME IN ({table_list_str})"
            elif dialect == 'postgresql':
                sql = f"SELECT table_name, column_name, data_type, '' FROM information_schema.columns WHERE table_schema = 'public' AND table_name IN ({table_list_str})"
            elif dialect == 'sqlserver':
                sql = f"SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, '' FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME IN ({table_list_str})"
            elif dialect == 'clickhouse':
                sql = f"SELECT table AS TABLE_NAME, name AS COLUMN_NAME, type AS DATA_TYPE, '' FROM system.columns WHERE database = currentDatabase() AND table IN ({table_list_str})"
            else:
                raise HTTPException(status_code=400, detail="不支持的数据库")

            df = tenant_vn.run_sql(sql)
            for _, row in df.iterrows():
                t = str(row.iloc[0])
                c_name = str(row.iloc[1])
                c_type = str(row.iloc[2])
                c_comment = str(row.iloc[3]) if pd.notna(row.iloc[3]) else ""
                if c_comment.lower() in ["nan", "none", "null"]: c_comment = ""
                comment_str = f" -- {c_comment}" if c_comment else ""
                if t not in table_dict: table_dict[t] = []
                table_dict[t].append(f"{c_name} {c_type}{comment_str}")

        trained_count = 0
        schema_for_prompt = "" 
        for t_name, cols in table_dict.items():
            ddl_str = f"CREATE TABLE {t_name} (\n  " + ",\n  ".join(cols) + "\n);"
            tenant_vn.train(ddl=ddl_str) 
            schema_for_prompt += ddl_str + "\n\n"
            trained_count += 1
        return {"status": "success", "message": f"成功同步了 {trained_count} 张表！"}

        # # --- 3. 修复大模型生成推荐问题的逻辑（使用真实客户端） ---
        # try:
        #     safe_db_name = active_db_name.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
        #     cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{tenant_id}_{safe_db_name}.json") 
        #     prompt = f"你是一个资深数据分析师。当前表结构：\n{schema_for_prompt[:4000]}\n请推测12个业务分析问题。要求包含icon(Emoji), title, desc。输出严格JSON数组。"
            
        #     # 强制使用真实的 real_client 发送请求
        #     response = real_client.chat.completions.create(
        #         model=target_llm["model"], 
        #         messages=[{"role": "user", "content": prompt}], 
        #         temperature=0.8
        #     )
        #     json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
        #     if json_str:
        #         with open(cache_file, "w", encoding="utf-8") as f:
        #             json.dump(json.loads(json_str.group()), f, ensure_ascii=False, indent=2)
        # except Exception as cache_err:
        #     print(f"⚠️ 推荐问题自动生成失败（不影响训练主流程）: {str(cache_err)}")

        # return {"status": "success", "message": f"成功同步了 {trained_count} 张表，并为您生成了专属题库！"}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"同步表结构失败: {str(e)}")

@router.get("/api/system_settings")
async def get_system_settings(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    
    settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
    has_llms = len(settings.get("saved_llms", [])) > 0
    if has_llms and not settings.get("default_llm_id"): 
        settings["default_llm_id"] = settings["saved_llms"][0]["id"]
        
    return settings

@router.post("/api/system_settings")
async def update_system_settings(req: SystemSettingsRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    try:
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if not tenant:
            raise HTTPException(status_code=404, detail="租户实体不存在")
            
        settings = dict(tenant.settings) if tenant.settings else get_default_tenant_settings()
        
        if req.temperature is not None: settings["temperature"] = float(req.temperature)
        if req.temperature_analyze is not None: settings["temperature_analyze"] = float(req.temperature_analyze)
        if req.temperature_suggest is not None: settings["temperature_suggest"] = float(req.temperature_suggest)
        if req.context_len is not None: settings["context_len"] = int(req.context_len)
        if req.max_limit is not None: settings["max_limit"] = int(req.max_limit)
        if req.timeout is not None: settings["timeout"] = int(req.timeout)
        if req.rbac_policies is not None: settings["rbac_policies"] = req.rbac_policies
        if req.saved_llms is not None: settings["saved_llms"] = req.saved_llms
        if req.default_llm_id is not None: settings["default_llm_id"] = req.default_llm_id
        
        tenant.settings = settings
        db.commit()
        
        active_name = app_state.active_db_names.get(tenant_id)
        if tenant_id in app_state.vn_instances:
            del app_state.vn_instances[tenant_id]

        if active_name:
            tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
            if tenant and tenant.settings:
                sources = tenant.settings.get("saved_data_sources", [])
                current_source = next((s for s in sources if s.get("name") == active_name or s.get("id") in active_name), None)
                if current_source:
                    _connect_with_source_config(current_source, tenant_id)
            
        return {"status": "success", "message": "系统全局配置已生效！"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"配置保存失败: {str(e)}")