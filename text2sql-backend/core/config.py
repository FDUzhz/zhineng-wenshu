import os
import json
from dotenv import load_dotenv

load_dotenv()

# 确保数据目录存在
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
os.makedirs(DATA_DIR, exist_ok=True)

DEFAULT_API_KEY = os.getenv("DEFAULT_API_KEY", "")
DEFAULT_BASE_URL = os.getenv("DEFAULT_BASE_URL", "https://api.openai.com/v1")
DEFAULT_MODEL_NAME = os.getenv("DEFAULT_MODEL_NAME", "gpt-3.5-turbo")

# 必须先执行解析逻辑，准备好大模型配置
env_llm_config = {"saved_llms": [], "default_llm_id": ""}
try:
    llm_env_str = os.getenv("LLM", "{}")
    if llm_env_str.strip():
        parsed_llm = json.loads(llm_env_str)
        # 兼容处理，防止 .env 格式写错
        if isinstance(parsed_llm, dict):
            env_llm_config["saved_llms"] = parsed_llm.get("saved_llms", [])
            env_llm_config["default_llm_id"] = parsed_llm.get("default_llm_id", "")
        elif isinstance(parsed_llm, list):
            # 如果依然有人写成了数组，强制转换
            env_llm_config["saved_llms"] = parsed_llm
            if parsed_llm:
                env_llm_config["default_llm_id"] = parsed_llm[0].get("id", "")
except Exception as e:
    print(f"⚠️ 解析 .env 中的 LLM 配置失败: {e}，将使用空配置启动。")


# 在工厂函数中，注入刚才解析好的环境变量
def get_default_tenant_settings():
    """工厂函数：当新企业入驻时，自动为他生成一套默认的干净配置"""
    return {
        "temperature": 0.1,
        "context_len": 4,
        "max_limit": 500,
        "timeout": 30,
        # 把硬编码的 [] 替换为全局解析好的环境变量！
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


# # 系统用户表
# SYSTEM_USERS_TABLE = {
#     "xiaofeng_admin": {"password": "xiaofeng", "role": "platform_admin", "tenant_id": "SYSTEM"},

#     "admin": {"password": "admin123", "role": "admin", "tenant_id": "default_tenant"},
#     "workspace": {"password": "work123", "role": "workspace_admin", "tenant_id": "default_tenant"},
#     "user": {"password": "user123", "role": "user", "tenant_id": "default_tenant"}
# }

# # 装载
# SYSTEM_SETTINGS_TABLE = {
#     "default_tenant": get_default_tenant_settings()
# }