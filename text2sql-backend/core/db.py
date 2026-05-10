from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

from core.settings import get_settings

_settings = get_settings()
SQLALCHEMY_DATABASE_URL = _settings.database_url

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in SQLALCHEMY_DATABASE_URL else {},
    pool_pre_ping=True if "sqlite" not in SQLALCHEMY_DATABASE_URL else False,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """依赖注入函数：每次请求获取一个独立的数据库 Session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
