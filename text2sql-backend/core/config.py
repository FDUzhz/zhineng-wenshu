import os
from dotenv import load_dotenv
import json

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
    "admin": {"password": "admin123", "role": "admin"},
    "workspace": {"password": "work123", "role": "workspace_admin"},
    "user": {"password": "user123", "role": "user"}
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
        "admin": [
            'manage_db',    # 数据库连接管理 (挂载/切换数据库)
            'manage_asset', # 数据资产管理 (同步表结构、生成推荐问题)
            'train_kb_personal',    # 管理个人专属业务规则
            'train_kb_global',  # 管理全局共享业务规则
            'train_kb_sql',     # 管理标准 SQL 经验库
            'config_llm',   # 配置和管理大模型、系统级参数
            'switch_llm',   # 切换当前使用的大模型
            'ai_analysis',  # AI 数据探索 (使用对话框进行自然语言查询)
            'view_sql',     # 查看 SQL 源码
            'edit_sql',     # 编辑并执行 SQL
        ],
        "workspace_admin": [
            "manage_db", 
            "manage_asset", 
            'train_kb_personal',
            "train_kb", 
            "ai_analysis",
            "switch_llm",
            "view_sql"
        ],
        "user": [
            "ai_analysis",
            'train_kb_personal'
        ]
    },
    "saved_llms": [], 
    "default_llm_id": "",
    "saved_data_sources": [],
    "default_data_source_id": ""
}

env_llms_str = os.getenv("LLM")
if env_llms_str:
    try:
        # 支持解析格式: '[{"别名": "...", "model_name": "...", "url": "...", "api_key": "..."}]'
        env_llms = json.loads(env_llms_str)
        for idx, llm in enumerate(env_llms):
            llm_id = f"env_llm_{idx}"
            SYSTEM_SETTINGS_TABLE["saved_llms"].append({
                "id": llm_id,
                "name": llm.get("别名", f"预设模型 {idx+1}"),
                "model": llm.get("model_name", ""),
                "base_url": llm.get("url", ""),
                "api_key": llm.get("api_key", "")
            })
        if SYSTEM_SETTINGS_TABLE["saved_llms"]:
            # 默认将环境变量里的第一个模型设为系统默认
            SYSTEM_SETTINGS_TABLE["default_llm_id"] = SYSTEM_SETTINGS_TABLE["saved_llms"][0]["id"]
        print(f"✅ 成功从 .env 自动装载了 {len(env_llms)} 个大模型节点！")
    except Exception as e:
        print(f"⚠️ 解析 .env 中的 LLM 配置失败: {e}")