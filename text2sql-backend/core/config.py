import os
from dotenv import load_dotenv

load_dotenv()

DEFAULT_API_KEY = os.getenv("LLM_API_KEY", "")
DEFAULT_BASE_URL = os.getenv("LLM_BASE_URL", "")
DEFAULT_MODEL_NAME = os.getenv("LLM_MODEL_NAME", "")

# ==========================================
# 全局统一的系统物理数据存储目录
# ==========================================
DATA_DIR = "./data"
os.makedirs(DATA_DIR, exist_ok=True) # 启动时如果不存在会自动创建 data 文件夹

# 系统模拟用户库
SYSTEM_USERS_TABLE = {
    "admin": {"password": "admin123", "role": "admin", "hide_sql_source": False},
    "workspace": {"password": "work123", "role": "workspace_admin", "hide_sql_source": False},
    "user": {"password": "user123", "role": "user", "hide_sql_source": False}
}

# 系统模拟配置库
SYSTEM_SETTINGS_TABLE = {
    "llm_base_url": "", 
    "llm_model": "",
    "llm_api_key": "",
    # 新增：底层物理防线与AI控制参数
    "temperature": 0.1,
    "context_len": 4,
    "max_limit": 500,
    "timeout": 30,
    "rbac_policies": {
        "admin": ["manage_db", "manage_asset", "train_kb", "config_llm", "ai_analysis"],
        "workspace_admin": ["manage_db", "manage_asset", "train_kb", "ai_analysis"],
        "user": ["ai_analysis"]
    }
}