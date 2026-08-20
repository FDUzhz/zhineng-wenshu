"""
结构化日志模块。

基于 structlog 提供统一的结构化日志输出，替代全代码库中的 print() 调用。
每条日志自动附加 request_id、tenant_id、username 等上下文信息，
支持 JSON 格式输出以便日志采集系统索引。

用法:
    from core.logging import get_logger, RequestLogger
    logger = get_logger()
    logger.info("处理请求", tenant_id="xxx")
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading
import uuid

import structlog

from core.settings import get_settings


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SETUP_LOCK = threading.Lock()
_managed_handlers: list[logging.Handler] = []


def _resolve_log_file(raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    return path if path.is_absolute() else _PROJECT_ROOT / path


def setup_logging():
    """
    初始化全局日志配置。

    在 main.py 导入和应用启动阶段调用，设置 structlog 的处理链：
    - 按日志级别过滤
    - 添加 ISO 时间戳
    - 格式化异常堆栈
    - 控制台输出（无 ANSI 颜色，便于容器环境采集）
    - 可配置的滚动文件输出，并接管 uvicorn 访问日志
    """
    global _managed_handlers

    with _SETUP_LOCK:
        settings = get_settings()
        level = getattr(logging, settings.log_level.upper(), logging.INFO)
        formatter = logging.Formatter("%(message)s")

        handlers: list[logging.Handler] = []
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        handlers.append(console_handler)

        raw_log_file = str(settings.log_file or "").strip()
        if raw_log_file:
            log_path = _resolve_log_file(raw_log_file)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=max(1, int(settings.log_max_bytes)),
                backupCount=max(1, int(settings.log_backup_count)),
                encoding="utf-8",
                delay=True,
            )
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)

        root = logging.getLogger()
        root.setLevel(level)
        root.handlers = handlers.copy()

        # uvicorn 使用独立 logger 且默认不向 root 传播，需要显式共用处理器，
        # 才能让启动信息和访问日志一并进入滚动文件。
        for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            target_logger = logging.getLogger(logger_name)
            target_logger.setLevel(level)
            target_logger.handlers = handlers.copy()
            target_logger.propagate = False

        old_handlers = _managed_handlers
        _managed_handlers = handlers
        for old_handler in old_handlers:
            if old_handler not in handlers:
                old_handler.close()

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
    """
    获取一个 structlog 日志器。

    所有模块通过此函数获取日志器，确保统一的结构化日志格式。

    Returns:
        structlog.stdlib.BoundLogger: 可绑定额外上下文的日志器
    """
    return structlog.get_logger(**kwargs)


class RequestLogger:
    """
    请求级日志器。

    每次 API 请求创建独立的 RequestLogger 实例，
    自动生成唯一的 request_id 并绑定 tenant_id 和 username，
    确保同一请求的所有日志可被追踪和关联。

    用法:
        req_logger = RequestLogger(tenant_id="xxx", username="admin")
        req_logger.info("开始执行 SQL 生成管线")
    """

    def __init__(self, tenant_id: str = "", username: str = ""):
        self.logger = structlog.get_logger().bind(
            request_id=str(uuid.uuid4())[:8],  # 8 位短 UUID，足够在单次部署中唯一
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
