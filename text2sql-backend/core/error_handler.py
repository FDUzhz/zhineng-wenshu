"""
FastAPI exception handlers：将 AppException 子类映射为统一 JSON 响应。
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


async def app_exception_handler(request: Request, exc: AppException):
    status = _STATUS_MAP.get(exc.code, 500)
    return _build_error_response(exc, status)


async def llm_exception_handler(request: Request, exc: LLMException):
    return _build_error_response(exc, 502)


async def sql_generation_exception_handler(request: Request, exc: SQLGenerationException):
    return _build_error_response(exc, 422)


async def sql_execution_exception_handler(request: Request, exc: SQLExecutionException):
    return _build_error_response(exc, 502)


async def tenant_not_found_handler(request: Request, exc: TenantNotFoundException):
    return _build_error_response(exc, 404)


async def db_connection_exception_handler(request: Request, exc: DatabaseConnectionException):
    return _build_error_response(exc, 502)


async def isolation_violation_handler(request: Request, exc: IsolationViolationException):
    return _build_error_response(exc, 403)


async def configuration_exception_handler(request: Request, exc: ConfigurationException):
    return _build_error_response(exc, 500)


def register_exception_handlers(app):
    """在 main.py 的 startup 阶段注册所有异常处理器。"""
    app.add_exception_handler(AppException, app_exception_handler)
    app.add_exception_handler(LLMException, llm_exception_handler)
    app.add_exception_handler(SQLGenerationException, sql_generation_exception_handler)
    app.add_exception_handler(SQLExecutionException, sql_execution_exception_handler)
    app.add_exception_handler(TenantNotFoundException, tenant_not_found_handler)
    app.add_exception_handler(DatabaseConnectionException, db_connection_exception_handler)
    app.add_exception_handler(IsolationViolationException, isolation_violation_handler)
    app.add_exception_handler(ConfigurationException, configuration_exception_handler)
