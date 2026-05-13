"""
统一异常层次体系。

所有业务异常继承自 AppException 基类，由 core/error_handler.py 的
FastAPI exception handlers 统一映射为标准的 JSON 错误响应。
使用异常而非返回 error 字段可确保错误不会被意外吞没。
"""


class AppException(Exception):
    """
    业务异常基类。

    所有业务层异常均继承此类，由全局 exception handler 捕获并转换为
    统一的 {"error": {"code": ..., "message": ..., "detail": ...}} JSON 响应。

    Attributes:
        code: 机器可读错误码，用于前端分支处理或告警路由
        message: 面向用户的可读错误描述
        detail: 附加的上下文信息字典（如错误的 SQL 片段、相关参数等）
    """
    def __init__(self, message: str, code: str = "APP_ERROR", detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class LLMException(AppException):
    """
    LLM 调用失败异常。

    涵盖网络超时、API Key 无效、速率限制、模型无响应等场景。
    在重试策略耗尽后抛出。
    """
    def __init__(self, message: str, model: str = "", detail: dict | None = None):
        super().__init__(message, code="LLM_ERROR", detail=detail)
        self.model = model


class SQLGenerationException(AppException):
    """
    SQL 生成管线整体失败异常。

    当所有重试轮次（默认最多 3 轮）均未能通过语法校验、
    安全校验或实际执行时抛出。携带最后一轮的 SQL 和失败原因供调试。
    """
    def __init__(self, message: str, last_sql: str = "", failure_reason: str = "", detail: dict | None = None):
        super().__init__(message, code="SQL_GENERATION_ERROR", detail=detail)
        self.last_sql = last_sql
        self.failure_reason = failure_reason


class SQLExecutionException(AppException):
    """
    SQL 执行失败异常。

    在 SQL 语法正确但由于数据库端原因（超时、权限不足、
    表/列不存在、死锁等）执行失败时抛出。
    """
    def __init__(self, message: str, sql: str = "", db_error: str = "", detail: dict | None = None):
        super().__init__(message, code="SQL_EXECUTION_ERROR", detail=detail)
        self.sql = sql
        self.db_error = db_error


class TenantNotFoundException(AppException):
    """
    租户不存在异常。

    当请求的 tenant_id 在数据库中查无记录时抛出。
    """
    def __init__(self, tenant_id: str = ""):
        super().__init__(f"企业不存在: {tenant_id}", code="TENANT_NOT_FOUND")
        self.tenant_id = tenant_id


class DatabaseConnectionException(AppException):
    """
    数据库连接失败异常。

    当无法建立到业务数据库（MySQL/PG/SQLite 等）的连接时抛出，
    可能原因包括网络不通、凭据错误、数据库服务未启动等。
    """
    def __init__(self, message: str, db_type: str = "", detail: dict | None = None):
        super().__init__(message, code="DB_CONNECTION_ERROR", detail=detail)
        self.db_type = db_type


class IsolationViolationException(AppException):
    """
    租户数据隔离违规异常。

    当生成的 SQL 缺少必要的 CustomerId 过滤条件时抛出，
    由 AST 校验器检测并拦截，防止跨租户数据泄露。
    """
    def __init__(self, message: str, sql: str = "", detail: dict | None = None):
        super().__init__(message, code="ISOLATION_VIOLATION", detail=detail)
        self.sql = sql


class ConfigurationException(AppException):
    """
    配置错误异常。

    当必要的环境变量缺失或配置格式不正确时抛出，
    例如 JWT 密钥未设置、数据库 URL 格式无效等。
    """
    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message, code="CONFIGURATION_ERROR", detail=detail)
