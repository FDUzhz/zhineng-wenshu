"""
结构化日志：基于 structlog，自动绑定 request_id / tenant_id / username。
替换全代码库的 print() 调用。
"""
import logging
import sys
import uuid

import structlog

from core.settings import get_settings


def setup_logging():
    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    # stdlib logging → stdout（structlog 通过 LoggerFactory 桥接到此）
    root = logging.getLogger()
    root.setLevel(level)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root.handlers = [handler]

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.dev.ConsoleRenderer(colors=False),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(**kwargs) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(**kwargs)


class RequestLogger:
    """请求级日志器，绑定 request_id、tenant_id、username。"""

    def __init__(self, tenant_id: str = "", username: str = ""):
        self.logger = structlog.get_logger().bind(
            request_id=str(uuid.uuid4())[:8],
            tenant_id=tenant_id,
            username=username,
        )

    def debug(self, msg: str, **kwargs):
        self.logger.debug(msg, **kwargs)

    def info(self, msg: str, **kwargs):
        self.logger.info(msg, **kwargs)

    def warning(self, msg: str, **kwargs):
        self.logger.warning(msg, **kwargs)

    def error(self, msg: str, **kwargs):
        self.logger.error(msg, **kwargs)
