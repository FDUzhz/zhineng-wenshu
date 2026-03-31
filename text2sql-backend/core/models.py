from sqlalchemy import Column, Integer, String, Boolean, JSON, ForeignKey, DateTime
from core.db import Base
import datetime

class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(String(50), primary_key=True, index=True) # 如 tenant_netease
    name = Column(String(100))
    # 租户的全局配置，直接用 JSON 存比较灵活
    settings = Column(JSON, default={}) 

class User(Base):
    __tablename__ = "users"
    username = Column(String(50), primary_key=True, index=True)
    password_hash = Column(String(255))
    role = Column(String(20), default="user")
    tenant_id = Column(String(50), ForeignKey("tenants.id"))

class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id = Column(String(100), primary_key=True)
    title = Column(String(200))
    db_name = Column(String(200))
    username = Column(String(50), ForeignKey("users.username"))
    tenant_id = Column(String(50), ForeignKey("tenants.id"))
    messages = Column(JSON, default=[]) # 存储该会话的所有对话列表
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)

class Dashboard(Base):
    __tablename__ = "dashboards"
    id = Column(String(100), primary_key=True)
    name = Column(String(200))
    db_name = Column(String(200))
    username = Column(String(50), ForeignKey("users.username"))
    tenant_id = Column(String(50), ForeignKey("tenants.id"))
    items = Column(JSON, default=[]) # 存放图表小部件的布局和数据源