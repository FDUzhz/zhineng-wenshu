import os
import urllib.request
import shutil
from openai import OpenAI
from fastapi import APIRouter, HTTPException
from schemas.payloads import DBConnectRequest, LLMConfigRequest, TrainTablesRequest, AddUserRequest
from core.state import app_state
from core.config import SYSTEM_SETTINGS_TABLE, DEFAULT_API_KEY, DATA_DIR, SYSTEM_USERS_TABLE
from core.vanna_custom import CustomizedVanna
from schemas.payloads import SystemSettingsRequest
import re

router = APIRouter()

@router.get("/api/status")
async def get_system_status():
    return {
        "active_db": app_state.ACTIVE_DB_NAME,
        "llm_configured": app_state.is_llm_configured,
        "current_llm": app_state.CURRENT_LLM_MODEL
    }

@router.post("/api/connect_sample_db")
async def connect_sample_db():
    try:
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
        return {"status": "success", "message": "已成功挂载示例音乐库"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"切换示例数据库失败: {str(e)}")

@router.post("/api/connect_db")
async def connect_db(req: DBConnectRequest):
    # 提前声明变量，防止在生成路径前就报错导致 except 里找不到变量
    vector_db_path = None 
    try:
        safe_db_name = f"{req.db_type}_{req.database}".replace(".", "_").replace("-", "_")
        vector_db_path = os.path.join(DATA_DIR, f"chroma_db_{safe_db_name}")
        
        # 这一步会在磁盘上瞬间创建出 ChromaDB 文件夹
        new_vn = CustomizedVanna(client=app_state.client, config={'model': app_state.CURRENT_LLM_MODEL, 'dialect': req.db_type, 'path': vector_db_path})
        new_vn.allow_llm_to_see_data = True

        # 这里如果密码错误或IP不通，会抛出 Exception 直接跳到 except 块
        if req.db_type == "mysql":
            new_vn.connect_to_mysql(host=req.host, dbname=req.database, user=req.username, password=req.password, port=req.port)
        elif req.db_type == "postgresql":
            new_vn.connect_to_postgres(host=req.host, dbname=req.database, user=req.username, password=req.password, port=req.port)
        else:
            raise HTTPException(status_code=400, detail="目前仅支持 MySQL 和 PostgreSQL")
            
        app_state.vn = new_vn
        app_state.ACTIVE_DB_NAME = f"{req.db_type}: {req.database}"
        return {"status": "success", "message": f"成功挂载数据库: {req.database}，请在【数据资产管家】中勾选表进行同步！"}
        
    except Exception as e:
        # 清理机制：连接失败时的“擦屁股”逻辑
        if vector_db_path and os.path.exists(vector_db_path):
            try:
                shutil.rmtree(vector_db_path, ignore_errors=True)
            except Exception as cleanup_error:
                print(f"清理遗留 ChromaDB 文件夹失败: {cleanup_error}")
                
        raise HTTPException(status_code=500, detail=f"数据库连接失败: {str(e)}")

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
        else: return {"tables": []}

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

        if dialect == 'mysql':
            sql = f"SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, COLUMN_COMMENT FROM information_schema.columns WHERE table_schema = '{db_name}' AND TABLE_NAME IN ({table_list_str})"
        elif dialect == 'postgresql':
            sql = f"SELECT table_name, column_name, data_type, '' FROM information_schema.columns WHERE table_schema = 'public' AND table_name IN ({table_list_str})"
        else: raise HTTPException(status_code=400, detail="不支持的数据库")

        df = app_state.vn.run_sql(sql)
        table_dict = {}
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
