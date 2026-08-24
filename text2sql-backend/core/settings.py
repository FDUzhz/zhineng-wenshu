"""
统一配置管理模块。

使用 pydantic-settings 从环境变量和 .env 文件读取所有配置项，
全代码库通过 get_settings() 单例获取统一配置，避免硬编码散布。
"""

import os
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    应用全局配置类。

    所有配置项均支持从环境变量或 .env 文件覆盖，未设置时使用下方默认值。
    配置分类涵盖 LLM、安全、数据库、缓存、日志、限流等功能域。
    """

    # ---- LLM 默认配置 ----
    # 新租户注册时，若未指定 LLM，将使用这些默认值连接 OpenAI 兼容 API
    default_llm_api_key: str = ""
    default_llm_base_url: str = "https://api.openai.com/v1"
    default_llm_model: str = "gpt-4o-mini"

    # ---- 安全 ----
    # JWT 签名密钥：生产环境务必通过环境变量覆盖此默认值
    jwt_secret_key: str = "super-secret-saas-key-change-this-in-production"
    # Dedicated key material for encrypted analysis metadata. Production should
    # set this independently so JWT rotation does not invalidate stored names.
    analysis_metadata_encryption_key: str = ""
    jwt_expire_minutes: int = 60 * 24  # Token 有效期，默认 24 小时

    # ---- 数据库 ----
    # SQLAlchemy 数据库连接 URL，默认使用 SQLite 文件存储
    # 可通过环境变量切换为 MySQL/PostgreSQL 等生产级数据库
    database_url: str = "sqlite:///./saas_production.db"

    # ---- CORS ----
    # 允许跨域访问的前端源列表，逗号分隔
    cors_origins: str = (
        "http://localhost:5173,"
        "http://localhost:8000,"
        "http://1.117.204.112,"
        "http://1.117.204.112:5173,"
        "http://1.117.204.112:8080"
    )
    cors_origin_regex: str = r"^https?://(localhost|127\.0\.0\.1|1\.117\.204\.112)(:\d+)?$"

    # ---- SQL 执行器 ----
    # ThreadPoolExecutor 最大工作线程数，控制并行 SQL 执行的并发上限
    sql_max_workers: int = 24
    # 允许返回的最大数据行数，防止全表扫描撑爆内存
    sql_max_limit: int = 500
    # 单条 SQL 执行超时时间（秒），超时后强制终止
    sql_timeout_seconds: float = 30.0

    # ---- 缓存 ----
    # 精确 SQL 缓存 TTL（秒），同一问题命中缓存直接返回结果
    exact_cache_ttl_seconds: int = 1800
    # RAG 相似问题缓存 TTL（秒），语义相似问题可复用 RAG 检索结果
    rag_cache_ttl_seconds: int = 300

    # ---- 日志 ----
    # 全局日志级别：DEBUG / INFO / WARNING / ERROR
    log_level: str = "INFO"
    # 滚动日志文件。相对路径以仓库根目录为基准，设为空字符串可禁用文件输出。
    log_file: str = "text2sql-backend/backend.log"
    # 单个日志文件上限与历史文件保留数。
    log_max_bytes: int = 20 * 1024 * 1024
    log_backup_count: int = 5

    # ---- 速率限制 ----
    # 每个客户端 IP 每分钟最大请求数（仅对 /api/chat/ask 和 /api/chat/run_sql 生效）
    rate_limit_per_minute: int = 30

    # ---- 功能开关 ----
    # 是否启用复杂查询规划器（多智能体拆解-调度-聚合管线）
    enable_complex_planner: bool = True
    # 是否启用严格表检查：业务规则匹配后，还会验证规则涉及的表是否在 SQL 的 FROM 子句中
    enable_rule_strict_table_check: bool = False

    # ---- BGE 模型 ----
    # BAAI/bge-m3 向量模型的 HuggingFace 镜像端点，国内部署时使用镜像加速下载
    bge_m3_mirror_endpoint: str = "https://hf-mirror.com"
    # 启动时是否允许联网下载 BGE 模型。默认只使用本地缓存，避免离线环境启动失败。
    bge_m3_allow_network_on_startup: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # 忽略未定义的环境变量，避免误报
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    """
    获取全局 Settings 单例。

    首次调用时从环境变量和 .env 文件加载配置，
    后续调用直接返回已缓存的实例，避免重复解析。
    """
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
