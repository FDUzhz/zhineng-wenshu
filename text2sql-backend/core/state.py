import os
import urllib.request
from openai import OpenAI
from core.config import DATA_DIR
from core.vanna_custom import CustomizedVanna

class AppState:
    def __init__(self):
        self.vn_instances = {}
        self.active_db_names = {}
        self.active_db_types = {}
        
        # 提供一个底层的 Dummy Client，仅仅是为了骗过 Vanna 实例化时的强校验，
        # 真正的密钥和模型会在 chat.py 提问时被动态覆盖。
        self.client = OpenAI(api_key="REDACTED_CREDENTIAL", base_url="https://api.openai.com/v1")
        self.CURRENT_LLM_MODEL = "gpt-3.5-turbo" 

        # 仅为默认的体验租户挂载一次示例库
        self._init_sample_db("default_tenant")

    def get_vn(self, tenant_id: str):
        if tenant_id not in self.vn_instances:
            print(f"🔒 [多租户引擎] 正在为企业租户 [{tenant_id}] 挂载专属的物理向量隔离区...")
            tenant_vector_path = os.path.join(DATA_DIR, f'chroma_{tenant_id}')
            
            vn = CustomizedVanna(client=self.client, config={
                'model': self.CURRENT_LLM_MODEL, 
                'dialect': 'sqlite', 
                'path': tenant_vector_path
            })
            vn.allow_llm_to_see_data = True 
            
            self.vn_instances[tenant_id] = vn
            
        return self.vn_instances[tenant_id]

    def _init_sample_db(self, tenant_id: str):
        sqlite_path = os.path.join(DATA_DIR, "Chinook.sqlite")
        if not os.path.exists(sqlite_path): 
            print("正在下载示例数据库 Chinook.sqlite...")
            urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)
        
        vn = self.get_vn(tenant_id)
        vn.connect_to_sqlite(sqlite_path)
        
        # 初始化该租户的活跃数据库标识
        self.active_db_names[tenant_id] = "示例音乐库 (Chinook)"
        self.active_db_types[tenant_id] = "sqlite"
        
        print(f"正在加载基础表结构到企业 [{tenant_id}] 的向量库...")
        try:
            df_ddl = vn.run_sql("SELECT type, sql FROM sqlite_master WHERE sql is not null")
            for index, row in df_ddl.iterrows():
                vn.train(ddl=row['sql'])
            print("✅ 表结构加载完成")
        except Exception as e:
            print("⚠️ 表结构加载跳过或失败:", e)

# 实例化全局单例供所有 Router 使用
app_state = AppState()