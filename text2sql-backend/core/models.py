"""
SQLAlchemy ORM 数据模型定义。

定义了多租户 SaaS 平台的核心实体：租户(Tenant)、用户(User)、
会话(ChatSession)和仪表板(Dashboard)。
"""

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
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


class TableSemanticCard(Base):
    """业务表语义卡片。

    卡片按租户、数据源和物理表名隔离，作为 DDL 向量文档的业务语义补充。
    card_json 保留结构化字段，便于前端编辑和后续扩展。
    """
    __tablename__ = "table_semantic_cards"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "data_source_id", "table_name",
            name="uq_table_semantic_card_source_table",
        ),
        Index("ix_table_semantic_cards_source", "tenant_id", "data_source_id"),
    )

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(50), ForeignKey("tenants.id"), nullable=False, index=True)
    data_source_id = Column(String(200), nullable=False, default="", index=True)
    table_name = Column(String(300), nullable=False)
    card_json = Column(JSON, nullable=False, default=dict)
    generated_by = Column(String(20), nullable=False, default="llm")
    model_name = Column(String(200), default="")
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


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


class AnalysisRun(Base):
    """A durable execution record independent from chat message JSON."""

    __tablename__ = "analysis_runs"
    __table_args__ = (
        Index("ix_analysis_runs_owner_session", "tenant_id", "username", "session_id", "created_at"),
        Index("ix_analysis_runs_tenant_status", "tenant_id", "status", "updated_at"),
        UniqueConstraint("tenant_id", "username", "idempotency_key", name="uq_analysis_run_owner_idempotency"),
    )

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(50), ForeignKey("tenants.id"), nullable=False, index=True)
    username = Column(String(50), nullable=False, index=True)
    session_id = Column(String(100), nullable=False, index=True)
    db_name = Column(String(200), nullable=False)
    question = Column(Text, nullable=False)
    normalized_question = Column(Text, default="")
    status = Column(String(40), nullable=False, default="CREATED", index=True)
    mode = Column(String(20), nullable=False, default="simple")
    trigger_mode = Column(String(20), nullable=False, default="auto")
    parent_run_id = Column(String(64), nullable=True, index=True)
    root_run_id = Column(String(64), nullable=True, index=True)
    template_version_id = Column(String(64), nullable=True)
    idempotency_key = Column(String(200), nullable=True)
    planner_model = Column(String(200), default="")
    reasoner_model = Column(String(200), default="")
    policy_snapshot = Column(JSON, default=dict)
    context_snapshot = Column(JSON, default=dict)
    plan_version = Column(Integer, nullable=False, default=0)
    event_seq = Column(Integer, nullable=False, default=0)
    lease_owner = Column(String(200), nullable=True, index=True)
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    heartbeat_at = Column(DateTime, nullable=True)
    first_artifact_at = Column(DateTime, nullable=True)
    report_completed_at = Column(DateTime, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class AnalysisSource(Base):
    """A source discovered for a run; discovery never blocks execution."""

    __tablename__ = "analysis_sources"
    __table_args__ = (
        UniqueConstraint("run_id", "source_key", name="uq_analysis_source_run_key"),
        Index("ix_analysis_sources_run_status", "run_id", "status"),
    )

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), ForeignKey("analysis_runs.id"), nullable=False, index=True)
    source_key = Column(String(300), nullable=False)
    display_name = Column(String(300), nullable=False)
    physical_name_encrypted = Column(Text, nullable=True)
    # Legacy compatibility column. New writes keep it NULL; startup migration
    # encrypts and clears historical plaintext values.
    physical_name = Column(String(500), nullable=True)
    source_type = Column(String(30), nullable=False, default="table")
    reason = Column(Text, default="")
    matched_fields = Column(JSON, default=list)
    confidence = Column(Float, nullable=True)
    usage = Column(JSON, default=dict)
    status = Column(String(30), nullable=False, default="candidate")
    preview_artifact_id = Column(String(64), nullable=True)
    preview_status = Column(String(20), nullable=False, default="pending")
    discovered_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class AnalysisStep(Base):
    """A durable unit in an analysis DAG."""

    __tablename__ = "analysis_steps"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_analysis_step_idempotency"),
        Index("ix_analysis_steps_run_status", "run_id", "status"),
    )

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), ForeignKey("analysis_runs.id"), nullable=False, index=True)
    logical_key = Column(String(200), nullable=False)
    plan_version = Column(Integer, nullable=False, default=1)
    step_type = Column(String(30), nullable=False)
    title = Column(String(300), default="")
    question = Column(Text, default="")
    status = Column(String(40), nullable=False, default="PENDING", index=True)
    dependencies = Column(JSON, default=list)
    input_artifact_ids = Column(JSON, default=list)
    execution_spec = Column(JSON, default=dict)
    attempt = Column(Integer, nullable=False, default=1)
    max_attempts = Column(Integer, nullable=False, default=2)
    idempotency_key = Column(String(200), nullable=False)
    error_code = Column(String(100), nullable=True)
    safe_error_message = Column(Text, nullable=True)
    internal_error_ref = Column(String(200), nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class ResultArtifact(Base):
    """An immutable, versioned result produced by an analysis step."""

    __tablename__ = "result_artifacts"
    __table_args__ = (
        UniqueConstraint("step_id", "version", name="uq_result_artifact_step_version"),
        Index("ix_result_artifacts_owner_run", "tenant_id", "username", "run_id"),
    )

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), ForeignKey("analysis_runs.id"), nullable=False, index=True)
    step_id = Column(String(64), ForeignKey("analysis_steps.id"), nullable=True, index=True)
    tenant_id = Column(String(50), nullable=False, index=True)
    username = Column(String(50), nullable=False, index=True)
    db_name = Column(String(200), nullable=False)
    artifact_type = Column(String(30), nullable=False, default="table")
    version = Column(Integer, nullable=False, default=1)
    supersedes_artifact_id = Column(String(64), nullable=True)
    parent_artifact_id = Column(String(64), nullable=True)
    schema_json = Column(JSON, default=list)
    data_json = Column(JSON, default=list)
    preview_json = Column(JSON, default=list)
    profile_json = Column(JSON, default=dict)
    filter_spec = Column(JSON, default=list)
    row_count = Column(Integer, nullable=False, default=0)
    column_count = Column(Integer, nullable=False, default=0)
    is_truncated = Column(Boolean, nullable=False, default=False)
    storage_kind = Column(String(30), nullable=False, default="inline_json")
    storage_uri = Column(Text, nullable=True)
    content_hash = Column(String(128), nullable=False, default="")
    query_hash = Column(String(128), nullable=False, default="")
    query_sql = Column(Text, nullable=True)
    source_snapshot = Column(JSON, default=dict)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class AnalysisEvent(Base):
    """Persisted SSE event used for replay after refresh or reconnect."""

    __tablename__ = "analysis_events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_analysis_event_run_seq"),
        Index("ix_analysis_events_run_created", "run_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(64), ForeignKey("analysis_runs.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    event_type = Column(String(80), nullable=False)
    entity_type = Column(String(30), nullable=False, default="run")
    entity_id = Column(String(64), nullable=True)
    payload = Column(JSON, default=dict)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class InsightReport(Base):
    """A versioned report that references artifacts instead of copying rows."""

    __tablename__ = "insight_reports"
    __table_args__ = (
        UniqueConstraint("run_id", "version", name="uq_insight_report_run_version"),
    )

    id = Column(String(64), primary_key=True)
    run_id = Column(String(64), ForeignKey("analysis_runs.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(30), nullable=False, default="generating")
    title = Column(String(300), default="")
    summary = Column(Text, default="")
    sections = Column(JSON, default=list)
    result_blocks = Column(JSON, default=list)
    claims = Column(JSON, default=list)
    suggestions = Column(JSON, default=list)
    artifact_ids = Column(JSON, default=list)
    verification = Column(JSON, default=dict)
    model_snapshot = Column(JSON, default=dict)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class AnalysisTemplate(Base):
    """Reusable, governed identity for a verified analysis path."""

    __tablename__ = "analysis_templates"
    __table_args__ = (
        Index("ix_analysis_templates_tenant_status", "tenant_id", "status", "scope"),
    )

    id = Column(String(64), primary_key=True)
    tenant_id = Column(String(50), ForeignKey("tenants.id"), nullable=False, index=True)
    owner_username = Column(String(50), nullable=False, index=True)
    name = Column(String(300), nullable=False)
    description = Column(Text, default="")
    scope = Column(String(20), nullable=False, default="personal")
    status = Column(String(20), nullable=False, default="draft")
    source_run_id = Column(String(64), ForeignKey("analysis_runs.id"), nullable=False)
    current_version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


class AnalysisTemplateVersion(Base):
    __tablename__ = "analysis_template_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_analysis_template_version"),
    )

    id = Column(String(64), primary_key=True)
    template_id = Column(String(64), ForeignKey("analysis_templates.id"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    definition = Column(JSON, default=dict)
    parameter_schema = Column(JSON, default=dict)
    verification = Column(JSON, default=dict)
    created_by = Column(String(50), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)
