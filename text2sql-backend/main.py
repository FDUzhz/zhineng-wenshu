from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import auth, chat, database, knowledge
from routers import sessions
from core import metrics
import core.state

from core.db import engine, Base, SessionLocal
from core.models import Tenant, User
from core.config import get_default_tenant_settings
from core.settings import get_settings
from core.logging import setup_logging, get_logger
from core.error_handler import register_exception_handlers
from core.rate_limit import rate_limit_middleware

setup_logging()
logger = get_logger()

app = FastAPI(title="小蜂助手 API")

# 注册统一异常处理器
register_exception_handlers(app)

# 自动映射，如果发现没有表，自动创建 .db 文件和表结构
Base.metadata.create_all(bind=engine)

_settings = get_settings()


@app.on_event("startup")
def startup_event():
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


# CORS origins from settings
origins = [o.strip() for o in _settings.cors_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 速率限制中间件（对 /api/chat/ask 和 /api/chat/run_sql 限流）
app.middleware("http")(rate_limit_middleware)

app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(database.router)
app.include_router(knowledge.router)
app.include_router(sessions.router)
app.include_router(metrics.router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
