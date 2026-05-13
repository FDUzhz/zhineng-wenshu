"""
速率限制中间件模块。

基于滑动窗口算法实现客户端级别的请求速率限制，
对 /api/chat/ask 和 /api/chat/run_sql 等敏感端点进行保护，
防止单个客户端过度占用 LLM 和数据库资源。
"""

import time
from collections import defaultdict
from threading import Lock

from fastapi import Request, HTTPException

from core.settings import get_settings


class RateLimiter:
    """
    基于滑动窗口的速率限制器。

    为每个客户端（按 IP）维护一个请求时间戳列表，
    窗口外的旧记录自动清理，窗口内的请求数超过阈值则拒绝。

    Attributes:
        max_requests: 窗口内允许的最大请求数
        window_seconds: 滑动窗口大小（秒）
    """

    def __init__(self, max_requests: int = 30, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._store: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()  # 保护 _store 的线程安全

    def _clean_window(self, key: str, now: float):
        """
        清理窗口外的过期记录。

        移除所有早于 (now - window_seconds) 的时间戳，
        防止内存无限制增长。
        """
        cutoff = now - self.window_seconds
        self._store[key] = [t for t in self._store[key] if t > cutoff]

    def is_allowed(self, key: str) -> bool:
        """
        检查并记录请求是否被允许。

        操作是原子的（由 Lock 保护）：先清理过期记录，
        再判断当前窗口内的请求数是否超限。
        未被限流的请求会自动记录时间戳。

        Args:
            key: 客户端标识（通常为 IP 地址）

        Returns:
            bool: True 表示允许通过，False 表示触发限流
        """
        now = time.time()
        with self._lock:
            self._clean_window(key, now)
            if len(self._store[key]) >= self.max_requests:
                return False
            self._store[key].append(now)
            return True


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    """获取全局 RateLimiter 单例。"""
    global _limiter
    if _limiter is None:
        settings = get_settings()
        _limiter = RateLimiter(
            max_requests=settings.rate_limit_per_minute,
            window_seconds=60,
        )
    return _limiter


# 需要限流的 API 路径集合
RATE_LIMITED_PATHS = {"/api/chat/ask", "/api/chat/run_sql"}


async def rate_limit_middleware(request: Request, call_next):
    """
    FastAPI 中间件：对敏感接口执行速率限制。

    对 RATE_LIMITED_PATHS 中的路径检查客户端 IP 的请求频率，
    触发限流时返回 HTTP 429 Too Many Requests。

    Args:
        request: FastAPI 请求对象
        call_next: 下一个中间件或路由处理器

    Returns:
        Response: 正常响应或 429 错误
    """
    if request.url.path in RATE_LIMITED_PATHS:
        limiter = get_rate_limiter()
        client_ip = request.client.host if request.client else "unknown"
        if not limiter.is_allowed(client_ip):
            raise HTTPException(status_code=429, detail="请求频率超限，请稍后再试")
    return await call_next(request)
