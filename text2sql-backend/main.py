"""
FastAPI 应用入口模块。

负责组装和启动 Text2SQL SaaS 服务，包括：
- 框架初始化：CORS 中间件、异常处理器、速率限制
- 数据库初始化：自动建表、平台种子数据（SYSTEM 租户 + 默认体验租户）
- 路由注册：认证、对话、数据库管理、知识库、会话同步、监控指标

启动：python main.py → uvicorn 监听 0.0.0.0:8080
"""

import asyncio
import contextlib

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import analysis, auth, chat, database, knowledge
from routers import sessions as session_routes
from core import metrics
import core.state

from core.db import engine, Base, SessionLocal
from core.models import Tenant, User
from core.config import get_default_tenant_settings
from core.settings import get_settings
from core.logging import setup_logging, get_logger
from core.error_handler import register_exception_handlers
from core.rate_limit import rate_limit_middleware
from services.analysis.lease import mark_expired_runs_recoverable
from services.analysis.retention import cleanup_expired_analysis_data
from services.analysis.schema_maintenance import ensure_analysis_runtime_schema

# 初始化结构化日志（必须在任何 logger 使用前调用）
setup_logging()
logger = get_logger()

app = FastAPI(title="小蜂助手 API")

# 注册统一异常处理器（将 AppException 子类映射为结构化 JSON 错误响应）
register_exception_handlers(app)

# 自动创建数据库表结构（如已存在则跳过——不会覆盖已有表）
Base.metadata.create_all(bind=engine)

# 全局设置单例（pydantic-settings 自动从 .env / 环境变量加载）
_settings = get_settings()


def _run_analysis_maintenance():
    db = SessionLocal()
    try:
        recovered_run_ids = mark_expired_runs_recoverable(db)
        retention_result = cleanup_expired_analysis_data(
            db,
            event_retention_days=int(get_default_tenant_settings().get("analysis_event_retention_days", 30)),
        )
        return recovered_run_ids, retention_result
    finally:
        db.close()


async def _analysis_maintenance_loop():
    interval = max(300, int(get_default_tenant_settings().get("analysis_cleanup_interval_seconds", 3600)))
    while True:
        await asyncio.sleep(interval)
        try:
            recovered_run_ids, retention_result = await asyncio.to_thread(_run_analysis_maintenance)
            if recovered_run_ids:
                logger.warning("检测到执行器中断的分析任务，已标记为可恢复", run_count=len(recovered_run_ids))
            if retention_result["deleted_artifacts"] or retention_result["deleted_events"]:
                logger.info("分析数据保留清理完成", **retention_result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("分析维护任务失败，将在下一周期重试", error=str(exc))


@app.on_event("startup")
async def startup_event():
    """
    FastAPI 启动生命周期事件。

    执行平台数据库的初始化检查：
    1. 若 SYSTEM 租户不存在则创建，并初始化 platform_admin 上帝账号
    2. 若 default_tenant 体验租户不存在则创建，并初始化 admin / workspace_admin / user
       三个示例账号，使用默认租户设置（含演示 LLM 配置和 RBAC 策略）
    """
    # python main.py 时 uvicorn 会在导入应用后重置自身 logger；
    # 启动阶段再绑定一次，确保访问日志也写入滚动文件。
    setup_logging()
    upgraded_columns = ensure_analysis_runtime_schema(engine)
    if upgraded_columns:
        logger.info("已自动补齐分析运行所需数据库字段", columns=upgraded_columns)
    recovered_run_ids, retention_result = _run_analysis_maintenance()
    if recovered_run_ids:
        logger.warning("检测到执行器中断的分析任务，已标记为可恢复", run_count=len(recovered_run_ids))
    if retention_result["deleted_artifacts"] or retention_result["deleted_events"]:
        logger.info("分析数据保留清理完成", **retention_result)

    db = SessionLocal()
    # 检查是否已经有上帝账号，没有则自动创建
    sys_tenant = db.query(Tenant).filter(Tenant.id == "SYSTEM").first()
    if not sys_tenant:
        logger.info("正在初始化平台基础数据...")
        db.add(Tenant(id="SYSTEM", settings={}))
        db.add(User(username="xiaofeng_admin", password_hash="xiaofeng", role="platform_admin", tenant_id="SYSTEM"))

    # 检查是否已有默认体验企业
    def_tenant = db.query(Tenant).filter(Tenant.id == "default_tenant").first()
    if not def_tenant:
        db.add(Tenant(id="default_tenant", settings=get_default_tenant_settings()))
        db.add(User(username="admin", password_hash="admin123", role="admin", tenant_id="default_tenant"))
        db.add(User(username="workspace", password_hash="work123", role="workspace_admin", tenant_id="default_tenant"))
        db.add(User(username="user", password_hash="user123", role="user", tenant_id="default_tenant"))

    db.commit()
    db.close()
    app.state.analysis_maintenance_task = asyncio.create_task(_analysis_maintenance_loop())


@app.on_event("shutdown")
async def shutdown_event():
    task = getattr(app.state, "analysis_maintenance_task", None)
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


# 从 settings 解析 CORS 允许的源站列表（支持逗号分隔的多个域名）
origins = [o.strip() for o in _settings.cors_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=_settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 速率限制中间件（基于滑动窗口算法，对 /api/chat/ask 和 /api/chat/run_sql 限流）
app.middleware("http")(rate_limit_middleware)

# 注册各功能模块路由
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(database.router)
app.include_router(knowledge.router)
app.include_router(session_routes.router)
app.include_router(analysis.router)
app.include_router(metrics.router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
