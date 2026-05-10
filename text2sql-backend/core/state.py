import os
import urllib.request
from openai import OpenAI
from core.config import DATA_DIR
from core.vanna_custom import CustomizedVanna
from core.settings import get_settings
from core.logging import get_logger

_settings = get_settings()
logger = get_logger()


class AppState:
    def __init__(self):
        self.vn_instances = {}
        self.active_db_names = {}
        self.active_db_types = {}

        self.client = OpenAI(api_key="REDACTED_CREDENTIAL", base_url="https://api.openai.com/v1")
        self.CURRENT_LLM_MODEL = "gpt-4o-mini"

        self._init_sample_db("default_tenant")

    def get_vn(self, tenant_id: str):
        if tenant_id not in self.vn_instances:
            logger.info("正在为企业租户挂载专属向量隔离区", tenant_id=tenant_id)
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
            logger.info("正在下载示例数据库 Chinook.sqlite...")
            urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)

        vn = self.get_vn(tenant_id)
        vn.connect_to_sqlite(sqlite_path)

        self.active_db_names[tenant_id] = "示例音乐库 (Chinook)"
        self.active_db_types[tenant_id] = "sqlite"

        logger.info("正在加载基础表结构到向量库", tenant_id=tenant_id)
        try:
            df_ddl = vn.run_sql("SELECT type, sql FROM sqlite_master WHERE sql is not null")
            for index, row in df_ddl.iterrows():
                vn.train(ddl=row['sql'])
            logger.info("表结构加载完成", tenant_id=tenant_id)
        except Exception as e:
            logger.warning("表结构加载跳过或失败", error=str(e))


app_state = AppState()
