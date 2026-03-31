from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# 生产环境请换成真实的 MySQL/PostgreSQL 地址
SQLALCHEMY_DATABASE_URL = "sqlite:///./saas_production.db" 
# SQLALCHEMY_DATABASE_URL = "mysql+pymysql://root:password@localhost/saas_db"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, 
    # check_same_thread 是 SQLite 特有的参数，MySQL 不需要
    connect_args={"check_same_thread": False} if "sqlite" in SQLALCHEMY_DATABASE_URL else {}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# 依赖注入函数：每次请求获取一个独立的数据库 Session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()