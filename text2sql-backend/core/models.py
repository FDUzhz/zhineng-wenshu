"""
SQLAlchemy ORM 数据模型定义。

定义了多租户 SaaS 平台的核心实体：租户(Tenant)、用户(User)、
会话(ChatSession)和仪表板(Dashboard)。
"""

from sqlalchemy import Column, Integer, String, Boolean, JSON, ForeignKey, DateTime
from core.db import Base
import datetime


class Tenant(Base):
    """
    租户（企业）模型。

    每个租户拥有独立的数据源配置、LLM 配置和 RBAC 策略，
    数据通过 customer_id 进行物理隔离。
    """
    __tablename__ = "tenants"
    id = Column(String(50), primary_key=True, index=True)          # 租户唯一标识，如 "tenant_netease"
    name = Column(String(100))                                      # 租户显示名称
    customer_id = Column(String(50), index=True)                    # 业务数据库中的 CustomerId，用于 SQL AST 级数据隔离
    settings = Column(JSON, default={})                             # 租户全局配置（LLM 列表、RBAC 策略等），JSON 灵活存储


class User(Base):
    """
    用户模型。

    采用复合主键 (tenant_id, username) 设计：
    - 不同租户可以有同名用户，彼此完全隔离
    - 同一租户内用户名唯一
    """
    __tablename__ = "users"
    username = Column(String(50), primary_key=True, index=True)
    tenant_id = Column(String(50), ForeignKey("tenants.id"), primary_key=True, index=True)
    password_hash = Column(String(255))                              # 明文密码的哈希值（当前为简化实现）
    role = Column(String(20), default="user")                        # 角色：admin / workspace_admin / user


class ChatSession(Base):
    """
    聊天会话模型。

    存储用户与 AI 的完整对话历史，支持会话持久化和跨设备恢复。
    """
    __tablename__ = "chat_sessions"
    id = Column(String(100), primary_key=True)                       # 会话唯一标识（UUID）
    title = Column(String(200))                                      # 会话标题（由首条消息自动生成）
    db_name = Column(String(200))                                    # 关联的数据源名称
    username = Column(String(50), index=True)                        # 创建者用户名
    tenant_id = Column(String(50), ForeignKey("tenants.id"), index=True)  # 所属租户
    messages = Column(JSON, default=[])                              # 对话消息列表 [{role, content, sql, data, ...}]
    updated_at = Column(DateTime, default=datetime.datetime.utcnow)  # 最后更新时间


class Dashboard(Base):
    """
    仪表板模型。

    存储用户创建的图表小部件布局和数据源配置，
    支持持久化保存和云端同步。
    """
    __tablename__ = "dashboards"
    id = Column(String(100), primary_key=True)                       # 仪表板唯一标识（UUID）
    name = Column(String(200))                                       # 仪表板名称
    db_name = Column(String(200))                                    # 关联的数据源名称
    username = Column(String(50), index=True)                        # 创建者用户名
    tenant_id = Column(String(50), ForeignKey("tenants.id"), index=True)  # 所属租户
    items = Column(JSON, default=[])                                 # 图表小部件数组 [{type, title, sql, x, y, w, h}]
