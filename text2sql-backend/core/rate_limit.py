"""
基于滑动窗口的简易速率限制中间件。
对 /api/chat/ask 和 /api/chat/run_sql 限流。
"""
import time
from collections import defaultdict
from threading import Lock

from fastapi import Request, HTTPException

from core.settings import get_settings


class RateLimiter:
    def __init__(self, max_requests: int = 30, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._store: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()

    def _clean_window(self, key: str, now: float):
        cutoff = now - self.window_seconds
        self._store[key] = [t for t in self._store[key] if t > cutoff]

    def is_allowed(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            self._clean_window(key, now)
            if len(self._store[key]) >= self.max_requests:
                return False
            self._store[key].append(now)
            return True


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        settings = get_settings()
        _limiter = RateLimiter(
            max_requests=settings.rate_limit_per_minute,
            window_seconds=60,
        )
    return _limiter


RATE_LIMITED_PATHS = {"/api/chat/ask", "/api/chat/run_sql"}


async def rate_limit_middleware(request: Request, call_next):
    """FastAPI middleware：对敏感接口限流。"""
    if request.url.path in RATE_LIMITED_PATHS:
        limiter = get_rate_limiter()
        client_ip = request.client.host if request.client else "unknown"
        if not limiter.is_allowed(client_ip):
            raise HTTPException(status_code=429, detail="请求频率超限，请稍后再试")
    return await call_next(request)
