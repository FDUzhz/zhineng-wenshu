import os
import urllib.request
from openai import OpenAI
from core.config import DEFAULT_API_KEY, DEFAULT_BASE_URL, DEFAULT_MODEL_NAME, SYSTEM_SETTINGS_TABLE, DATA_DIR
from core.vanna_custom import CustomizedVanna

class AppState:
    def __init__(self):
        self.settings = {
            "temperature": SYSTEM_SETTINGS_TABLE.get("temperature", 0.1),
            "context_len": SYSTEM_SETTINGS_TABLE.get("context_len", 4),
            "max_limit": SYSTEM_SETTINGS_TABLE.get("max_limit", 500), 
            "timeout": SYSTEM_SETTINGS_TABLE.get("timeout", 30),
            "rbac_policies": SYSTEM_SETTINGS_TABLE.get("rbac_policies", {})
        }
        db_api_key = SYSTEM_SETTINGS_TABLE.get("llm_api_key") or DEFAULT_API_KEY
        db_base_url = SYSTEM_SETTINGS_TABLE.get("llm_base_url") or DEFAULT_BASE_URL
        self.CURRENT_LLM_MODEL = SYSTEM_SETTINGS_TABLE.get("llm_model") or DEFAULT_MODEL_NAME

        # 记录大模型是否已配置的真实状态
        self.is_llm_configured = bool(db_api_key)
        
        # 如果没 Key，给个 dummy Key 骗过 OpenAI SDK 的初始化校验
        safe_api_key = db_api_key if db_api_key else "REDACTED_CREDENTIAL"
        self.client = OpenAI(
            api_key=safe_api_key,
            base_url=db_base_url 
        )

        default_vector_path = os.path.join(DATA_DIR, 'chroma_default')
        self.vn = CustomizedVanna(client=self.client, config={
            'model': self.CURRENT_LLM_MODEL, 
            'dialect': 'sqlite',
            'path': default_vector_path
        })
        self.vn.allow_llm_to_see_data = True 
        self.ACTIVE_DB_NAME = "示例音乐库 (Chinook)"
        self.ACTIVE_DB_TYPE = "sqlite"
        
        self._init_sample_db()

    def _init_sample_db(self):
        sqlite_path = os.path.join(DATA_DIR, "Chinook.sqlite")
        if not os.path.exists(sqlite_path): 
            print("正在下载示例数据库 Chinook.sqlite...")
            urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)
        self.vn.connect_to_sqlite(sqlite_path)
        
        print("正在加载基础表结构到向量库...")
        try:
            df_ddl = self.vn.run_sql("SELECT type, sql FROM sqlite_master WHERE sql is not null")
            for index, row in df_ddl.iterrows():
                self.vn.train(ddl=row['sql'])
            print("✅ 表结构加载完成")
        except Exception as e:
            print("⚠️ 表结构加载跳过或失败:", e)

# 实例化全局单例供所有 Router 使用
app_state = AppState()