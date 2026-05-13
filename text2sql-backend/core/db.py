"""
数据库引擎与会话管理模块。

创建 SQLAlchemy 引擎、会话工厂和声明式基类，
提供 FastAPI 依赖注入用的数据库会话生成器。
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from core.settings import get_settings

_settings = get_settings()
SQLALCHEMY_DATABASE_URL = _settings.database_url

# 创建数据库引擎
# SQLite 需要 check_same_thread=False 以支持多线程访问
# 非 SQLite 数据库启用 pool_pre_ping 以检测断连
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in SQLALCHEMY_DATABASE_URL else {},
    pool_pre_ping=True if "sqlite" not in SQLALCHEMY_DATABASE_URL else False,
)

# 会话工厂：每次请求通过 get_db() 获取独立 Session
# autocommit=False, autoflush=False 确保事务由业务代码显式控制
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# SQLAlchemy 声明式基类，所有 ORM 模型均继承自此类
Base = declarative_base()


def get_db():
    """
    FastAPI 依赖注入函数。

    为每个请求创建独立的数据库会话，请求结束后自动关闭。
    使用 yield 模式确保无论请求成功与否，会话都会被正确释放。

    用法:
        @app.get("/path")
        def handler(db: Session = Depends(get_db)):
            ...
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
