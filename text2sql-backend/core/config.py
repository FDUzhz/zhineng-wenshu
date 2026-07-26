"""
业务配置辅助模块。

负责解析 .env 中的旧格式 LLM 配置，并提供新租户默认设置的工厂函数。
新配置项统一使用 core/settings.py 中的 pydantic-settings 管理。
"""

import os
import json
from dotenv import load_dotenv

load_dotenv()

# 确保数据目录存在，用于存放 ChromaDB 向量库、SQLite 数据库文件等持久化数据
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
os.makedirs(DATA_DIR, exist_ok=True)

# 从 .env 解析 LLM 列表配置（兼容 LLM 环境变量的旧 JSON 格式）
# 格式示例：{"saved_llms": [{"id":"openai_1","api_key":"..."}], "default_llm_id":"openai_1"}
env_llm_config = {"saved_llms": [], "default_llm_id": ""}
try:
    llm_env_str = os.getenv("LLM", "{}")
    if llm_env_str.strip():
        parsed_llm = json.loads(llm_env_str)
        if isinstance(parsed_llm, dict):
            env_llm_config["saved_llms"] = parsed_llm.get("saved_llms", [])
            env_llm_config["default_llm_id"] = parsed_llm.get("default_llm_id", "")
        elif isinstance(parsed_llm, list):
            # 兼容纯列表格式：直接作为 saved_llms，第一个为默认
            env_llm_config["saved_llms"] = parsed_llm
            if parsed_llm:
                env_llm_config["default_llm_id"] = parsed_llm[0].get("id", "")
except Exception as e:
    from core.logging import get_logger
    get_logger().warning("解析 .env 中的 LLM 配置失败，将使用空配置启动", error=str(e))


def get_default_tenant_settings():
    """
    新租户默认配置工厂函数。

    当新企业入驻时，生成一套包含默认 LLM、RBAC 权限策略、
    缓存参数等的干净配置字典，存入 Tenant.settings JSON 字段。

    Returns:
        dict: 包含 temperature, context_len, rbac_policies 等默认值的配置字典
    """
    return {
        "temperature": 0.1,
        "context_len": 4,                      # RAG 检索上下文窗口大小（历史问答轮数）
        "max_limit": 500,                      # 单次 SQL 查询最大返回行数
        "timeout": 30,                          # SQL 执行超时（秒）
        "saved_llms": env_llm_config["saved_llms"],
        "default_llm_id": env_llm_config["default_llm_id"],
        "planner_llm_id": "",                  # 复杂查询规划器模型（空值时复用当前问答模型）
        "rag_ddl_top_k": 8,                    # 每次 RAG 最多召回的 DDL 表数
        "saved_data_sources": [],               # 数据源连接配置列表
        "default_data_source_id": "",           # 当前激活的数据源 ID
        "rbac_policies": {
            # admin：企业管理员，拥有所有权限
            "admin": [
                'manage_db', 'manage_asset', 'train_kb_personal', 'train_kb_global',
                'train_kb_sql', 'config_llm', 'switch_llm', 'ai_analysis', 'view_sql', 'edit_sql'
            ],
            # workspace_admin：工作区管理员，可管理数据源和知识库
            "workspace_admin": [
                "manage_db", "manage_asset", 'train_kb_personal',
                "train_kb", "ai_analysis", "switch_llm", "view_sql"
            ],
            # user：普通用户，仅可使用 AI 分析和企业专属知识库训练
            "user": [
                "ai_analysis", 'train_kb_personal'
            ]
        }
    }
