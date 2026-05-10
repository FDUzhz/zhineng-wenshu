import os
import json
from dotenv import load_dotenv

load_dotenv()

# 确保数据目录存在
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
os.makedirs(DATA_DIR, exist_ok=True)

# 从 .env 解析 LLM 配置（兼容旧格式）
env_llm_config = {"saved_llms": [], "default_llm_id": ""}
try:
    llm_env_str = os.getenv("LLM", "{}")
    if llm_env_str.strip():
        parsed_llm = json.loads(llm_env_str)
        if isinstance(parsed_llm, dict):
            env_llm_config["saved_llms"] = parsed_llm.get("saved_llms", [])
            env_llm_config["default_llm_id"] = parsed_llm.get("default_llm_id", "")
        elif isinstance(parsed_llm, list):
            env_llm_config["saved_llms"] = parsed_llm
            if parsed_llm:
                env_llm_config["default_llm_id"] = parsed_llm[0].get("id", "")
except Exception as e:
    from core.logging import get_logger
    get_logger().warning("解析 .env 中的 LLM 配置失败，将使用空配置启动", error=str(e))


def get_default_tenant_settings():
    """工厂函数：当新企业入驻时，自动生成一套默认的干净配置"""
    return {
        "temperature": 0.1,
        "context_len": 4,
        "max_limit": 500,
        "timeout": 30,
        "saved_llms": env_llm_config["saved_llms"],
        "default_llm_id": env_llm_config["default_llm_id"],
        "saved_data_sources": [],
        "default_data_source_id": "",
        "rbac_policies": {
            "admin": [
                'manage_db', 'manage_asset', 'train_kb_personal', 'train_kb_global',
                'train_kb_sql', 'config_llm', 'switch_llm', 'ai_analysis', 'view_sql', 'edit_sql'
            ],
            "workspace_admin": [
                "manage_db", "manage_asset", 'train_kb_personal',
                "train_kb", "ai_analysis", "switch_llm", "view_sql"
            ],
            "user": [
                "ai_analysis", 'train_kb_personal'
            ]
        }
    }
