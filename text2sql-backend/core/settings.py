"""
统一配置管理：pydantic-settings 读取环境变量 / .env 文件。
所有硬编码默认值集中在此，全代码库通过 `get_settings()` 获取。
"""
import os
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # ---- LLM ----
    default_llm_api_key: str = ""
    default_llm_base_url: str = "https://api.openai.com/v1"
    default_llm_model: str = "gpt-4o-mini"

    # ---- Security ----
    jwt_secret_key: str = "super-secret-saas-key-change-this-in-production"
    jwt_expire_minutes: int = 60 * 24  # 24 hours

    # ---- Database ----
    database_url: str = "sqlite:///./saas_production.db"

    # ---- CORS ----
    cors_origins: str = "http://localhost:5173,http://localhost:8000"

    # ---- SQL Executor ----
    sql_max_workers: int = 24
    sql_max_limit: int = 500
    sql_timeout_seconds: float = 30.0

    # ---- Cache ----
    exact_cache_ttl_seconds: int = 1800
    rag_cache_ttl_seconds: int = 300

    # ---- Logging ----
    log_level: str = "INFO"

    # ---- Rate Limit ----
    rate_limit_per_minute: int = 30

    # ---- Feature Flags ----
    enable_complex_planner: bool = True
    enable_rule_strict_table_check: bool = False

    # ---- BGE Model ----
    bge_m3_mirror_endpoint: str = "https://hf-mirror.com"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings
