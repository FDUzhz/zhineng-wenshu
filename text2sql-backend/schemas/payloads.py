"""
API 请求/响应数据模型模块。

定义所有 FastAPI 端点使用的 Pydantic 模型，涵盖：
- AI 训练数据管理（问答对、业务规则、表结构训练）
- 数据库连接配置（SQLite、MySQL、PostgreSQL、ClickHouse 等）
- LLM 配置与系统设置
- 用户认证与 RBAC 权限管理
- 会话与仪表板云同步
- 复杂查询多智能体管线数据交换
"""

from typing import Optional
from pydantic import BaseModel, Field


# =============================================================================
# AI 知识库训练相关模型
# =============================================================================

class TrainRequest(BaseModel):
    """问答对训练请求。

    用于向向量库中添加自然语言问题到 SQL 的映射，
    LLM 在生成 SQL 时会检索相似问题作为 Few-Shot 示例。

    Attributes:
        question: 自然语言问题文本
        sql: 对应的正确 SQL 语句（作为训练目标）
    """
    question: str
    sql: str
    scope: str = "tenant"
    dialect: Optional[str] = None


class TrainTablesRequest(BaseModel):
    """表结构训练请求。

    指定需要将哪些数据库表的 DDL 结构录入向量库，
    录入后 LLM 可以检索到表的列名、类型、注释等信息。

    Attributes:
        tables: 要训练的表名列表（需与数据库中实际表名一致）
    """
    tables: list[str]


class SemanticCardGenerateRequest(BaseModel):
    """为指定表基于当前 DDL 和业务知识生成语义卡片。"""
    table_name: str


class SemanticCardBatchGenerateRequest(BaseModel):
    """批量生成并自动保存多张表的语义卡片。"""
    tables: list[str]


class SemanticCardUpdateRequest(BaseModel):
    """人工修订表语义卡片。"""
    business_name: str = ""
    description: str = ""
    grain: str = ""
    aliases: list[str] = Field(default_factory=list)
    use_cases: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    joins: list[str] = Field(default_factory=list)


class DataAssetImportItem(BaseModel):
    """One exported data asset to restore into the active datasource."""
    name: str
    type: Optional[str] = None
    ddl: Optional[str] = None
    semantic_card: Optional[dict] = None


class DataAssetImportRequest(BaseModel):
    """Portable asset bundle; physical objects are validated before import."""
    assets: list[DataAssetImportItem]


class DocRequest(BaseModel):
    """业务规则文档录入请求。

    支持两种作用域：
    - global: 全局规则，本租户所有用户可见，以 [GLOBAL] 前缀标记
    - tenant: 企业规则，本租户所有用户可见，以 [TENANT:tenant_id] 前缀标记

    Attributes:
        content: 业务规则或术语定义的文本内容
        scope: 作用域，取值为 "global" 或 "tenant"
    """
    content: str
    scope: str = "global"


class KnowledgeValidationRequest(BaseModel):
    """知识库自动校验请求。

    Attributes:
        kind: 校验类型，docs 表示业务规则与术语，sqls 表示标准 SQL 经验库
        max_items: 单次最多校验条数，防止误触发过大的模型调用
    """
    kind: str
    max_items: int = 50


# =============================================================================
# 数据库连接相关模型
# =============================================================================

class DBConnectRequest(BaseModel):
    """数据库连接配置请求。

    支持多种数据源类型：sqlite_sample（内置示例）、sqlite_file（本地文件）、
    csv_file（CSV 导入）、sqlserver、clickhouse，以及原生支持的 mysql/postgresql 等。

    Attributes:
        db_type: 数据库类型标识（sqlite_sample / sqlite_file / csv_file / sqlserver / clickhouse / mysql / postgresql）
        host: 数据库主机地址（SQLite/CSV 时可选）
        port: 数据库端口（SQLite/CSV 时可选）
        username: 连接用户名
        password: 连接密码
        database: 数据库名称
        sqlite_path: SQLite 文件路径（仅 db_type=sqlite_file 时使用）
        csv_path: CSV 文件路径（仅 db_type=csv_file 时使用）
        csv_table_name: CSV 导入后的表名（仅 db_type=csv_file 时使用）
        source_name: 数据源显示名称（用于在 UI 中标识该连接）
        save_source: 是否将配置持久化到租户 settings 中
    """
    db_type: str
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = None
    database: Optional[str] = None
    sqlite_path: Optional[str] = None
    csv_path: Optional[str] = None
    csv_table_name: Optional[str] = None
    source_name: Optional[str] = None
    save_source: bool = True


class DataSourceSwitchRequest(BaseModel):
    """数据源切换请求。

    将当前租户的活跃数据源切换到指定 ID 的已保存数据源配置。

    Attributes:
        source_id: 目标数据源的唯一标识（对应 saved_data_sources 中的条目 ID）
    """
    source_id: str


# =============================================================================
# LLM 配置相关模型
# =============================================================================

class LLMConfigRequest(BaseModel):
    """LLM 连接信息配置请求。

    用于添加或更新已保存的 LLM 提供商信息。

    Attributes:
        api_key: LLM 提供商的 API 密钥
        base_url: LLM API 的 Base URL（如 https://api.openai.com/v1）
        model: 模型名称（如 gpt-4o-mini、deepseek-chat 等）
    """
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None


class SystemSettingsRequest(BaseModel):
    """系统全局设置更新请求。

    所有字段均为可选，仅更新前端传过来的非空字段。

    Attributes:
        api_key: 默认 LLM API 密钥
        base_url: 默认 LLM Base URL
        model: 默认模型名称
        temperature: SQL 生成温度参数（控制输出随机性）
        temperature_analyze: 分析/图表建议的温度参数
        temperature_suggest: 提示问题建议的温度参数
        context_len: LLM 上下文窗口大小（token 数）
        max_limit: SQL 查询结果的默认 LIMIT 上限
        rbac_policies: 基于角色的功能权限策略字典
        timeout: LLM 调用超时时间（秒）
        saved_llms: 已保存的多个 LLM 提供商列表
        default_llm_id: 当前使用的默认 LLM ID
        planner_llm_id: 复杂查询规划器使用的 LLM ID（仅管理员可配置）
        preview_semantic_llm_id: 数据探查字段语义解析使用的轻量 LLM ID
        rag_ddl_top_k: RAG 每次最多召回的 DDL 表数（仅管理员可配置）
        analysis_source_preview_max_columns: 中间数据源预览最多展示的字段数（仅管理员可配置）
    """
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None
    temperature: Optional[float] = None
    temperature_analyze: Optional[float] = None
    temperature_suggest: Optional[float] = None
    context_len: Optional[int] = None
    max_limit: Optional[int] = None
    rbac_policies: Optional[dict] = None
    timeout: Optional[int] = None
    saved_llms: Optional[list] = None
    default_llm_id: Optional[str] = None
    planner_llm_id: Optional[str] = None
    preview_semantic_llm_id: Optional[str] = None
    rag_ddl_top_k: Optional[int] = None
    rag_max_selected_sources: Optional[int] = None
    rag_vector_max_distance: Optional[float] = None
    rag_sql_min_relevance: Optional[float] = None
    analysis_source_preview_max_columns: Optional[int] = None
    analysis_run_enabled: Optional[bool] = None
    analysis_auto_reasoning: Optional[bool] = None
    analysis_adaptive_followup_enabled: Optional[bool] = None
    analysis_auto_report_enabled: Optional[bool] = None
    analysis_templates_enabled: Optional[bool] = None
    analysis_llm_sql_review_enabled: Optional[bool] = None
    analysis_source_preview_semantics_enabled: Optional[bool] = None


# =============================================================================
# AI 对话与 SQL 执行相关模型
# =============================================================================

class AskRequest(BaseModel):
    """自然语言查询请求（核心对话接口）。

    用户通过自然语言提问，后端调用 AI 管线生成并执行 SQL。

    Attributes:
        query: 用户的自然语言问题
        db_id: 数据源 ID（可选，默认使用租户当前激活的数据源）
        history: 对话历史消息数组，每条消息含 role 和 content
        llm_id: 指定使用的 LLM 配置 ID（可选，默认使用租户设置中的默认 LLM）
        force_refresh: 是否跳过缓存强制重新生成 SQL（默认 False 即优先使用缓存）
    """
    query: str
    db_id: Optional[str] = None
    history: list = []
    llm_id: Optional[str] = None
    force_refresh: bool = False
    analysis_run_id: Optional[str] = None


class RunSQLRequest(BaseModel):
    """手动 SQL 执行请求。

    允许用户直接提供 SQL 语句执行（经过安全校验和租户隔离注入）。

    Attributes:
        sql: 待执行的 SQL 语句（SELECT 为主，会经过三层安全防线校验）
        db: 数据源名称，默认为 mysql_sales_db
    """
    sql: str
    db: str = "mysql_sales_db"


class AnalyzeRequest(BaseModel):
    """AI 数据分析请求。

    对查询结果进行智能分析：图表推荐、趋势总结、业务洞察生成。
    也用于复杂查询管线中的子任务数据整合分析。

    Attributes:
        query: 用户原始问题（用于分析上下文）
        data: 待分析的查询结果数据（字典数组格式）
        llm_id: 指定使用的 LLM 配置 ID
        sub_results: 复杂查询中各子任务的执行结果列表
    """
    query: str
    data: list = Field(default_factory=list)
    llm_id: Optional[str] = None
    sub_results: list = Field(default_factory=list)
    analysis_run_id: Optional[str] = None
    artifact_ids: list[str] = Field(default_factory=list)
    automatic: bool = False


class AnswerFeedbackRequest(BaseModel):
    """AI 回答反馈请求。

    收集用户对 AI 回答质量的反馈，用于后续优化和改进。

    Attributes:
        query: 用户原始问题
        answer: AI 返回的回答文本
        sql: 关联的 SQL 语句（可选）
        feedback_type: 反馈类型（如 "like" / "dislike" / "cancel_dislike" / "correction"）
        feedback_reason: 用户补充的反馈原因（可选）
        business_logic: 前端展示的业务处理步骤（点赞时写入知识库）
        result_summary: 用户确认的结果结论摘要（点赞时写入知识库）
    """
    query: str
    answer: str
    sql: Optional[str] = None
    feedback_type: str
    feedback_reason: Optional[str] = None
    business_logic: Optional[str] = None
    result_summary: Optional[str] = None
    analysis_run_id: Optional[str] = None
    mode: Optional[str] = None


# =============================================================================
# 用户认证与租户管理相关模型
# =============================================================================

class LoginRequest(BaseModel):
    """用户登录请求。

    双重定位机制：通过 tenant_id 直接定位租户，或通过企业代码自动查表。

    Attributes:
        tenant_id: 租户唯一标识（可选，仅单租户模式时可省略）
        username: 用户名
        password: 明文密码（传输层由 HTTPS 保护）
    """
    tenant_id: Optional[str] = None
    username: str
    password: str


class RoleUpdateRequest(BaseModel):
    """用户角色更新请求。

    Attributes:
        role: 目标角色（admin / workspace_admin / user）
    """
    role: str


class AddUserRequest(BaseModel):
    """添加新用户请求。

    Attributes:
        username: 新用户的登录名
        password: 初始密码
        role: 角色（admin / workspace_admin / user）
    """
    username: str
    password: str
    role: str


class CreateTenantRequest(BaseModel):
    """平台级创建新租户请求。

    仅 platform_admin 角色可操作。同时创建租户记录和对应的超级管理员用户。

    Attributes:
        new_tenant_id: 新企业唯一标识（如 tenant_aliyun）
        root_username: 分配给该企业的超级管理员账号名
        root_password: 初始密码
    """
    new_tenant_id: str
    root_username: str
    root_password: str


class UpdateTenantRequest(BaseModel):
    """平台级更新租户信息请求。

    所有字段均为可选，仅更新传入的非空字段。

    Attributes:
        name: 租户新的显示名称
        root_username: 新的超级管理员用户名（修改后同步更新关联表）
        root_password: 新的超级管理员密码
    """
    name: Optional[str] = None
    root_username: Optional[str] = None
    root_password: Optional[str] = None


# =============================================================================
# 会话与仪表板云同步相关模型
# =============================================================================

class SessionSyncRequest(BaseModel):
    """对话会话同步请求。

    将前端本地会话状态推送到云端数据库持久化，
    支持跨设备恢复对话历史。

    Attributes:
        id: 会话唯一标识（前端生成）
        title: 会话标题（由 AI 自动生成或用户手动命名）
        db_name: 关联的数据源名称（用于按数据源筛选会话列表）
        messages: 完整的对话消息数组
    """
    id: str
    title: str
    db_name: str
    messages: Optional[list] = []


class SessionTitleRequest(BaseModel):
    """会话标题异步生成请求。

    在回答完成后由前端 fire-and-forget 触发，
    用 LLM 将用户问题概括为简短会话标题，不占用问答主链路耗时。

    Attributes:
        question: 触发本次会话的用户问题原文
    """
    question: str


class DashboardSyncRequest(BaseModel):
    """仪表板同步请求。

    将前端图表看板布局推送到云端，
    批量同步时采用对比更新策略：更新已有 + 创建新 + 删除前端已移除。

    Attributes:
        id: 仪表板唯一标识（前端生成）
        name: 仪表板名称
        db_name: 关联的数据源名称
        items: 仪表板中的图表小部件配置数组
    """
    id: str
    name: str
    db_name: str
    items: Optional[list] = []


# =============================================================================
# 复杂查询多智能体管线数据模型
# =============================================================================

class SubTaskResult(BaseModel):
    """复杂查询子任务的执行结果。

    每个子任务对应一个独立的 SQL 生成与执行管线，
    最终由汇总阶段整合所有子任务结果为最终回答。

    Attributes:
        id: 子任务序号（用于拓扑排序和结果归并）
        query: 子任务的查询问题文本
        title: 子任务标题（用于 UI 展示）
        sql: 子任务生成的 SQL 语句
        data: SQL 执行返回的结果数据
        chart_suggestion: AI 推荐的图表类型
        error: 子任务执行错误信息（如 SQL 生成失败或执行失败）
        elapsed_time: 子任务执行耗时（秒）
        token_usage: LLM 调用的 token 消耗详情
        timings: 子任务内部管线的分段耗时明细
        thought_process: AI 的思考过程文本（用于调试和可解释性）
        sql_generation_prompt: 生成 SQL 时发送给 LLM 的完整 prompt（用于调试）
        matched_rules: 匹配到的业务规则文档列表
    """
    id: int
    query: str
    title: str = ""
    dependencies: Optional[list] = None
    execution: Optional[str] = None
    post_process: Optional[dict] = None
    derived_from: Optional[list] = None
    sql: Optional[str] = None
    data: Optional[list] = None
    chart_suggestion: Optional[str] = None
    error: Optional[str] = None
    clarification_required: bool = False
    clarification_message: Optional[str] = None
    skipped: bool = False
    skip_reason: Optional[str] = None
    elapsed_time: Optional[float] = None
    token_usage: Optional[dict] = None
    timings: Optional[list] = None
    thought_process: Optional[str] = None
    sql_generation_prompt: Optional[str] = None
    matched_rules: Optional[list] = None


class ExtractRuleRequest(BaseModel):
    """从对话历史中提取业务规则的请求。

    用于 AI 对话结束后，自动从已完成的问答中提炼可复用的业务规则，
    存入知识库供后续查询参考。

    Attributes:
        history: 完整的对话历史记录数组
        llm_id: 指定使用的 LLM 配置 ID
        scope: 提取后的规则作用域（"tenant" 企业内可见 / "global" 全租户可见）
    """
    history: list
    llm_id: Optional[str] = None
    scope: str = "tenant"


class RefreshSuggestionsRequest(BaseModel):
    """刷新提示问题建议的请求。

    触发 AI 根据当前数据源结构和历史问题重新生成首页推荐问题列表。

    Attributes:
        llm_id: 指定使用的 LLM 配置 ID
    """
    llm_id: Optional[str] = None
