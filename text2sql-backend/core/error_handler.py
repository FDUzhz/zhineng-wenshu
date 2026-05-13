"""
FastAPI 全局异常处理器注册模块。

将 core/exceptions.py 中定义的 AppException 子类映射为
统一的 JSON 错误响应格式，确保前端收到一致的错误结构。
"""

from fastapi import Request
from fastapi.responses import JSONResponse

from core.exceptions import (
    AppException,
    LLMException,
    SQLGenerationException,
    SQLExecutionException,
    TenantNotFoundException,
    DatabaseConnectionException,
    IsolationViolationException,
    ConfigurationException,
)
from core.logging import get_logger

logger = get_logger()

# 错误码到 HTTP 状态码的映射表
# 502: 上游服务故障（LLM/DB 不可用）
# 422: 无法处理的实体（SQL 生成失败，语义层面）
# 404: 资源不存在
# 403: 权限/隔离违规
# 500: 内部配置/未知错误
_STATUS_MAP = {
    "LLM_ERROR": 502,
    "SQL_GENERATION_ERROR": 422,
    "SQL_EXECUTION_ERROR": 502,
    "TENANT_NOT_FOUND": 404,
    "DB_CONNECTION_ERROR": 502,
    "ISOLATION_VIOLATION": 403,
    "CONFIGURATION_ERROR": 500,
    "APP_ERROR": 500,
}


def _build_error_response(exc: AppException, status_code: int) -> JSONResponse:
    """
    构建统一的 JSON 错误响应。

    记录错误日志后返回标准格式的 JSONResponse，
    包含错误码、可读消息和可选的调试详情。

    Args:
        exc: 业务异常实例
        status_code: 对应的 HTTP 状态码

    Returns:
        JSONResponse: {"error": {"code": ..., "message": ..., "detail": ...}}
    """
    logger.error(
        exc.message,
        code=exc.code,
        detail=exc.detail,
    )
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "detail": exc.detail,
            }
        },
    )


# ---- 各异常类型的独立 handler ----
# 每个 handler 将特定异常类型映射为对应的 HTTP 状态码

async def app_exception_handler(request: Request, exc: AppException):
    """通用业务异常处理器：从 _STATUS_MAP 查找状态码。"""
    status = _STATUS_MAP.get(exc.code, 500)
    return _build_error_response(exc, status)


async def llm_exception_handler(request: Request, exc: LLMException):
    """LLM 调用失败 → 502 Bad Gateway"""
    return _build_error_response(exc, 502)


async def sql_generation_exception_handler(request: Request, exc: SQLGenerationException):
    """SQL 生成失败 → 422 Unprocessable Entity"""
    return _build_error_response(exc, 422)


async def sql_execution_exception_handler(request: Request, exc: SQLExecutionException):
    """SQL 执行失败 → 502 Bad Gateway"""
    return _build_error_response(exc, 502)


async def tenant_not_found_handler(request: Request, exc: TenantNotFoundException):
    """租户不存在 → 404 Not Found"""
    return _build_error_response(exc, 404)


async def db_connection_exception_handler(request: Request, exc: DatabaseConnectionException):
    """数据库连接失败 → 502 Bad Gateway"""
    return _build_error_response(exc, 502)


async def isolation_violation_handler(request: Request, exc: IsolationViolationException):
    """数据隔离违规 → 403 Forbidden"""
    return _build_error_response(exc, 403)


async def configuration_exception_handler(request: Request, exc: ConfigurationException):
    """配置错误 → 500 Internal Server Error"""
    return _build_error_response(exc, 500)


def register_exception_handlers(app):
    """
    在 FastAPI 应用启动时注册所有异常处理器。

    将每种 AppException 子类绑定到对应的 handler 函数，
    FastAPI 在路由处理过程中自动路由匹配的异常到相应 handler。

    Args:
        app: FastAPI 应用实例
    """
    app.add_exception_handler(AppException, app_exception_handler)
    app.add_exception_handler(LLMException, llm_exception_handler)
    app.add_exception_handler(SQLGenerationException, sql_generation_exception_handler)
    app.add_exception_handler(SQLExecutionException, sql_execution_exception_handler)
    app.add_exception_handler(TenantNotFoundException, tenant_not_found_handler)
    app.add_exception_handler(DatabaseConnectionException, db_connection_exception_handler)
    app.add_exception_handler(IsolationViolationException, isolation_violation_handler)
    app.add_exception_handler(ConfigurationException, configuration_exception_handler)
