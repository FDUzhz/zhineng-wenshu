"""
统一异常层次。所有业务异常继承自 AppException，
由 core/error_handler.py 的 FastAPI exception handlers 统一映射为 JSON 响应。
"""


class AppException(Exception):
    """业务异常基类。code 为机器可读错误码，message 为用户可读描述。"""
    def __init__(self, message: str, code: str = "APP_ERROR", detail: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


class LLMException(AppException):
    """LLM 调用失败（网络、超时、API key 无效等）"""
    def __init__(self, message: str, model: str = "", detail: dict | None = None):
        super().__init__(message, code="LLM_ERROR", detail=detail)
        self.model = model


class SQLGenerationException(AppException):
    """SQL 生成管线失败（所有轮次均未通过校验）"""
    def __init__(self, message: str, last_sql: str = "", failure_reason: str = "", detail: dict | None = None):
        super().__init__(message, code="SQL_GENERATION_ERROR", detail=detail)
        self.last_sql = last_sql
        self.failure_reason = failure_reason


class SQLExecutionException(AppException):
    """SQL 执行失败（超时、DB 报错等）"""
    def __init__(self, message: str, sql: str = "", db_error: str = "", detail: dict | None = None):
        super().__init__(message, code="SQL_EXECUTION_ERROR", detail=detail)
        self.sql = sql
        self.db_error = db_error


class TenantNotFoundException(AppException):
    """租户不存在"""
    def __init__(self, tenant_id: str = ""):
        super().__init__(f"企业不存在: {tenant_id}", code="TENANT_NOT_FOUND")
        self.tenant_id = tenant_id


class DatabaseConnectionException(AppException):
    """数据库连接失败"""
    def __init__(self, message: str, db_type: str = "", detail: dict | None = None):
        super().__init__(message, code="DB_CONNECTION_ERROR", detail=detail)
        self.db_type = db_type


class IsolationViolationException(AppException):
    """租户隔离条件缺失，安全拦截"""
    def __init__(self, message: str, sql: str = "", detail: dict | None = None):
        super().__init__(message, code="ISOLATION_VIOLATION", detail=detail)
        self.sql = sql


class ConfigurationException(AppException):
    """配置错误（缺少必要环境变量等）"""
    def __init__(self, message: str, detail: dict | None = None):
        super().__init__(message, code="CONFIGURATION_ERROR", detail=detail)
