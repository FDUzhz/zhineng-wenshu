"""
业务配置辅助模块。

负责解析 .env 中的旧格式 LLM 配置，并提供新租户默认设置的工厂函数。
新配置项统一使用 core/settings.py 中的 pydantic-settings 管理。
"""

import os
import json
from dotenv import load_dotenv

load_dotenv()

PLATFORM_TENANT_ID = "SYSTEM"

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
        "llm_timeout_sec": 150,                  # 单次 LLM HTTP 请求上限
        "context_llm_timeout_sec": 30,          # 追问判定/上下文消解单次请求上限
        "formatting_llm_timeout_sec": 20,       # 结果摘要单次请求上限
        "llm_max_retries": 0,                   # 禁用 SDK 隐式重试，避免单次调用耗时成倍放大
        "sql_pipeline_timeout_sec": 180,        # SQL 生成、校验与执行总预算
        "sql_execution_max_attempts": 2,        # 单次问答最多执行几条候选 SQL
        "analysis_max_parallel_sql": 3,          # 复杂分析同批 SQL 子任务最大并发数
        "complex_planner_timeout_sec": 75,       # 复杂度规划阶段独立预算
        "complex_decompose_timeout_sec": 90,     # 子任务拆解阶段独立预算
        "analysis_max_runtime_sec": 180,         # 拆解完成后的 SQL 执行阶段预算
        "complex_subtask_timeout_sec": 120,      # 单个复杂分析子任务总预算
        "complex_batch_timeout_sec": 150,        # 同一拓扑批次等待预算
        "saved_llms": env_llm_config["saved_llms"],
        "default_llm_id": env_llm_config["default_llm_id"],
        "planner_llm_id": "",                  # 复杂查询规划/拆解模型（空值时复用当前问答模型）
        "preview_semantic_llm_id": "",          # 样本字段语义模型（空值时优先选 Flash，再回退规划模型）
        "preview_semantic_timeout_sec": 25,       # 样本字段语义解析的独立超时预算
        "rag_ddl_top_k": 8,                    # 每次 RAG 最多召回的 DDL 表数
        "rag_max_selected_sources": 8,          # SQL 生成前最多保留的业务来源数（与预览线程数解耦）
        "rag_vector_max_distance": 1.2,          # Chroma 向量最大距离，超过即视为弱相关
        "rag_sql_min_relevance": 0.35,           # 标准 SQL 经验进入提示词的最低相关度
        "analysis_source_preview_max_columns": 12,  # 中间数据源预览最多展示字段数
        "saved_data_sources": [],               # 数据源连接配置列表
        "default_data_source_id": "",           # 当前激活的数据源 ID
        "business_kb_migrated_source_ids": [],  # 已迁移到共享业务知识库的数据源 ID
        "semantic_card_batch_regenerate_existing": False,  # 批量生成时是否覆盖已有语义卡片
        "analysis_run_enabled": True,            # 当前产品默认开启，管理员可按租户快速回退
        "analysis_auto_reasoning": True,
        "analysis_adaptive_replan": False,
        "analysis_adaptive_followup_enabled": True,
        "analysis_result_followup_enabled": True,  # 追问可直接处理上一轮结果，跳过重新取数
        "analysis_auto_report_enabled": True,
        "analysis_report_timeout_sec": 45,       # 综合报告生成硬时限
        "analysis_auto_report_max_tokens": 900,  # 自动报告优先低延迟精简输出
        "analysis_manual_report_max_tokens": 1800,
        "analysis_templates_enabled": True,
        # The database validator and AST safety gate remain mandatory.  This
        # optional second LLM pass is useful for diagnostic environments but
        # adds a full model round-trip to every ordinary query.
        "analysis_llm_sql_review_enabled": False,
        "analysis_event_persistence": True,
        "analysis_source_preview_for_analysts": True,
        "analysis_source_preview_semantics_enabled": True,
        "analysis_artifact_retention_days": 30,
        "analysis_filter_max_date_range_days": 3660,
        "analysis_event_retention_days": 30,
        "analysis_cleanup_interval_seconds": 3600,
        "rbac_policies": {
            # admin：企业管理员，拥有所有权限
            "admin": [
                'manage_db', 'manage_asset', 'train_kb_personal', 'train_kb_global',
                'train_kb_sql', 'config_llm', 'switch_llm', 'ai_analysis', 'view_sql', 'edit_sql',
                'view_source_preview'
            ],
            # workspace_admin：工作区管理员，可管理数据源和知识库
            "workspace_admin": [
                "manage_db", "manage_asset", 'train_kb_personal',
                "train_kb", "ai_analysis", "switch_llm", "view_sql", "view_source_preview"
            ],
            # user：普通用户，仅可使用 AI 分析和企业专属知识库训练
            "user": [
                "ai_analysis", 'train_kb_personal', 'view_source_preview'
            ]
        }
    }


def get_platform_settings(db) -> dict:
    """Load platform-level shared settings from the SYSTEM tenant."""
    try:
        from core.models import Tenant
    except Exception:
        return {}

    platform_tenant = db.query(Tenant).filter(Tenant.id == PLATFORM_TENANT_ID).first()
    if not platform_tenant or not isinstance(platform_tenant.settings, dict):
        return {}
    return dict(platform_tenant.settings)


def get_effective_tenant_settings(settings: dict | None = None, platform_settings: dict | None = None) -> dict:
    """Merge persisted tenant overrides onto current defaults.

    JSON settings created by an older release do not contain newly introduced
    feature flags.  Treating that partial document as complete silently keeps
    new UX capabilities disabled forever.  Explicit tenant values still win,
    while missing keys inherit the release default.
    """
    effective = get_default_tenant_settings()
    platform_settings = dict(platform_settings or {})
    tenant_settings = dict(settings or {})
    effective.update(platform_settings)
    effective.update(tenant_settings)

    inherited_if_empty = (
        ("saved_llms", []),
        ("default_llm_id", ""),
        ("planner_llm_id", ""),
        ("preview_semantic_llm_id", ""),
    )
    for key, empty_value in inherited_if_empty:
        platform_value = platform_settings.get(key)
        tenant_value = tenant_settings.get(key)
        if platform_value and tenant_value == empty_value:
            effective[key] = platform_value
    return effective
