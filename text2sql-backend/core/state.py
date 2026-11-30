"""
应用全局状态管理模块。

维护单例 AppState，管理各租户的 Vanna 实例、活跃数据库连接、
LLM 客户端初始化等应用级共享状态。
"""

import os
import urllib.request
from openai import OpenAI
from core.config import DATA_DIR, PLATFORM_TENANT_ID
from core.vanna_custom import CustomizedVanna
from core.settings import get_settings
from core.logging import get_logger
from services.rag_retriever import load_training_records_from_collections

_settings = get_settings()
logger = get_logger()


class AppState:
    """
    应用全局状态单例。

    职责：
    - 管理各租户的 CustomizedVanna 实例（懒加载 + 租户隔离 ChromaDB 路径）
    - 维护当前活跃的数据源名称和类型映射
    - 初始化示例数据库供演示体验
    - 持有全局 OpenAI 客户端供非租户级 API 调用

    Attributes:
        vn_instances: {tenant_id: CustomizedVanna} 租户级 Vanna 实例缓存
        active_db_names: {tenant_id: str} 租户当前激活的数据源名称
        active_db_types: {tenant_id: str} 租户当前激活的数据源类型（sqlite/mysql/pg 等）
        client: 全局 OpenAI 客户端（用于 LLM 调用，各租户可通过配置覆盖）
        CURRENT_LLM_MODEL: 全局默认 LLM 模型名
    """

    def __init__(self):
        self.vn_instances = {}
        self.business_kb_instances = {}
        self.shared_sql_instances = {}
        self.active_db_names = {}
        self.active_db_types = {}

        # 初始化全局 OpenAI 客户端，使用占位 API Key（实际调用时由租户配置覆盖）
        self.client = OpenAI(
            api_key=os.getenv("OPENAI_API_KEY") or "unused",
            base_url="https://api.openai.com/v1",
        )
        self.CURRENT_LLM_MODEL = "gpt-4o-mini"

        # 为默认租户初始化 Chinook 示例数据库
        self._init_sample_db("default_tenant")

    def get_vn(self, tenant_id: str):
        """
        获取租户专属的 Vanna 实例（懒加载）。

        首次调用时创建独立的 ChromaDB 向量存储路径，确保租户间数据完全隔离。
        后续调用返回已缓存的实例。

        Args:
            tenant_id: 租户唯一标识

        Returns:
            CustomizedVanna: 租户专属的 VN 实例，已配置独立向量库路径
        """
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

    def get_business_kb_vn(self, tenant_id: str):
        """
        获取租户共享的业务知识库 Vanna 实例。

        该实例只承载业务规则、术语字典和指标口径等 documentation
        训练数据，不绑定具体数据源。DDL 和 SQL few-shot 仍保留在
        当前数据源对应的 Vanna 实例中。
        """
        if tenant_id not in self.business_kb_instances:
            logger.info("正在为企业租户挂载共享业务知识库", tenant_id=tenant_id)
            kb_vector_path = os.path.join(DATA_DIR, f'chroma_kb_{tenant_id}')

            vn = CustomizedVanna(client=self.client, config={
                'model': self.CURRENT_LLM_MODEL,
                'dialect': 'generic',
                'path': kb_vector_path
            })
            vn.allow_llm_to_see_data = False

            self.business_kb_instances[tenant_id] = vn

        return self.business_kb_instances[tenant_id]

    def get_global_business_kb_vn(self):
        """Return the platform-wide business knowledge store."""
        return self.get_business_kb_vn(PLATFORM_TENANT_ID)

    def get_global_sql_vn(self):
        """Return the platform-wide standard SQL sample store."""
        if "global" not in self.shared_sql_instances:
            logger.info("正在挂载平台级标准 SQL 经验库")
            sql_vector_path = os.path.join(DATA_DIR, "chroma_sql_global")
            vn = CustomizedVanna(client=self.client, config={
                'model': self.CURRENT_LLM_MODEL,
                'dialect': 'generic',
                'path': sql_vector_path
            })
            vn.allow_llm_to_see_data = False
            self.shared_sql_instances["global"] = vn
        return self.shared_sql_instances["global"]

    def migrate_documentation_to_business_kb(self, tenant_id: str, source_vn) -> int:
        """
        Move legacy documentation from a data-source vector store into the
        tenant-level business knowledge store.
        """
        business_vn = self.get_business_kb_vn(tenant_id)
        if business_vn is source_vn:
            return 0

        rows = load_training_records_from_collections(source_vn, "documentation")
        rows = [row for row in rows if str(row.get("content", "")).strip()]
        if not rows:
            return 0

        existing_docs = {
            str(row.get("content", "")).strip()
            for row in load_training_records_from_collections(business_vn, "documentation")
            if str(row.get("content", "")).strip()
        }

        moved = 0
        for row in rows:
            doc = str(row.get("content", "")).strip()
            if doc not in existing_docs:
                business_vn.train(documentation=doc)
                existing_docs.add(doc)
                moved += 1

            row_id = str(row.get("id", "")).strip()
            if row_id:
                source_vn.remove_training_data(id=row_id)

        if moved:
            logger.info("已迁移数据源业务文档到共享知识库", tenant_id=tenant_id, count=moved)
        return moved

    def _init_sample_db(self, tenant_id: str):
        """
        初始化示例 Chinook 数据库。

        下载 Chinook.sqlite 并自动训练表结构到向量库，
        供默认租户快速体验功能。

        Args:
            tenant_id: 需要初始化示例数据库的租户 ID
        """
        sqlite_path = os.path.join(DATA_DIR, "Chinook.sqlite")
        if not os.path.exists(sqlite_path):
            logger.info("正在下载示例数据库 Chinook.sqlite...")
            urllib.request.urlretrieve("https://vanna.ai/Chinook.sqlite", sqlite_path)

        vn = self.get_vn(tenant_id)
        vn.connect_to_sqlite(sqlite_path)

        self.active_db_names[tenant_id] = "示例音乐库 (Chinook)"
        self.active_db_types[tenant_id] = "sqlite"

        # 自动提取所有表的 DDL 并训练到向量库
        logger.info("正在加载基础表结构到向量库", tenant_id=tenant_id)
        try:
            df_ddl = vn.run_sql("SELECT type, sql FROM sqlite_master WHERE sql is not null")
            for index, row in df_ddl.iterrows():
                vn.train(ddl=row['sql'])
            logger.info("表结构加载完成", tenant_id=tenant_id)
        except Exception as e:
            logger.warning("表结构加载跳过或失败", error=str(e))


# 全局应用状态单例
app_state = AppState()
