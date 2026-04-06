from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# 引入所有组装好的核心路由
from routers import auth, chat, database, knowledge
from routers import sessions
# 引入 state 用于触发系统启动时的初始化加载
import core.state 

from core.db import engine, Base, SessionLocal
from core.models import Tenant, User
from core.config import get_default_tenant_settings

app = FastAPI(title="小蜂助手 API")

# 自动映射，如果发现没有表，自动创建 .db 文件和表结构
Base.metadata.create_all(bind=engine)

# 初始化种子数据 (Seed DB)
@app.on_event("startup")
def startup_event():
    db = SessionLocal()
    
    # 检查是否已经有上帝账号，没有则自动创建
    sys_tenant = db.query(Tenant).filter(Tenant.id == "SYSTEM").first()
    if not sys_tenant:
        print("🌱 正在初始化平台基础数据...")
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

# Allowed origins (adjust to your frontend URL)
origins = [
    "http://1.117.204.112:8000",  # your frontend origin
    "http://localhost:8000",  # your frontend origin
    "http://localhost:5173",  # your frontend origin
    # add other origins if needed
]

# 配置中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

# 挂载路由 (按照业务模块解耦)
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(database.router)
app.include_router(knowledge.router)
app.include_router(sessions.router)

if __name__ == "__main__":
    import uvicorn
    # 在生产环境中，通过 `uvicorn main:app --host 0.0.0.0 --port 8080` 启动
    uvicorn.run(app, host="0.0.0.0", port=8080)