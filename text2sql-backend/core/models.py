from sqlalchemy import Column, Integer, String, Boolean, JSON, ForeignKey, DateTime
from core.db import Base
import datetime

class Tenant(Base):
    __tablename__ = "tenants"
    id = Column(String(50), primary_key=True, index=True) # 如 tenant_netease
    name = Column(String(100))
    customer_id = Column(String(50), index=True) # 与业务数据库中的 CustomerId 字段关联
    # 租户的全局配置，直接用 JSON 存比较灵活
    settings = Column(JSON, default={}) 

class User(Base):
    __tablename__ = "users"
    # 【关键改动】复合主键：(tenant_id, username)
    # 这样不同租户可以拥有相同的用户名，但同一租户内用户名唯一
    username = Column(String(50), primary_key=True, index=True)
    tenant_id = Column(String(50), ForeignKey("tenants.id"), primary_key=True, index=True)
    password_hash = Column(String(255))
    role = Column(String(20), default="user")

class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id = Column(String(100), primary_key=True)
    title = Column(String(200))
    db_name = Column(String(200))
    username = Column(String(50), index=True)  # 不再是 ForeignKey（因为主键变了）
    tenant_id = Column(String(50), ForeignKey("tenants.id"), index=True)
    messages = Column(JSON, default=[]) # 存储该会话的所有对话列表
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)
    # 💡 关系：通过 (tenant_id, username) 组合引用 User 表

class Dashboard(Base):
    __tablename__ = "dashboards"
    id = Column(String(100), primary_key=True)
    name = Column(String(200))
    db_name = Column(String(200))
    username = Column(String(50), index=True)  # 不再是 ForeignKey（因为主键变了）
    tenant_id = Column(String(50), ForeignKey("tenants.id"), index=True)
    items = Column(JSON, default=[]) # 存放图表小部件的布局和数据源
    # 💡 关系：通过 (tenant_id, username) 组合引用 User 表