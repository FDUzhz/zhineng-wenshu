"""Cancellable SQL execution helpers."""

from __future__ import annotations

import concurrent.futures
import threading
import uuid
from collections.abc import Callable


class QueryCancellationRegistry:
    """Track per-query cancellation callbacks without cross-cancelling peers."""

    def __init__(self):
        self._callbacks: dict[str, Callable[[], None]] = {}
        self._cancelled: set[str] = set()
        self._lock = threading.Lock()

    def register(self, query_id: str, callback: Callable[[], None]) -> None:
        cancel_immediately = False
        with self._lock:
            if query_id in self._cancelled:
                cancel_immediately = True
            else:
                self._callbacks[query_id] = callback
        if cancel_immediately:
            callback()

    def unregister(self, query_id: str) -> None:
        with self._lock:
            self._callbacks.pop(query_id, None)
            self._cancelled.discard(query_id)

    def cancel(self, query_id: str) -> bool:
        with self._lock:
            self._cancelled.add(query_id)
            callback = self._callbacks.get(query_id)
        if callback is None:
            return False
        callback()
        return True


def install_cancellable_runner(tenant_vn, execute_query: Callable) -> None:
    """Install normal and query-id-aware runners on a Vanna instance.

    ``execute_query`` receives ``(sql, query_id, register_cancel)``. The
    registration callback must receive a driver-specific cancellation action
    after the physical connection or cursor has been created.
    """

    registry = QueryCancellationRegistry()

    def run_sql_cancellable(sql: str, query_id: str | None = None):
        active_query_id = query_id or uuid.uuid4().hex

        def register_cancel(callback: Callable[[], None]) -> None:
            registry.register(active_query_id, callback)

        try:
            return execute_query(sql, active_query_id, register_cancel)
        finally:
            registry.unregister(active_query_id)

    tenant_vn.run_sql_cancellable = run_sql_cancellable
    tenant_vn.cancel_sql = registry.cancel
    tenant_vn.run_sql = lambda sql: run_sql_cancellable(sql)
    tenant_vn.run_sql_is_set = True


def execute_sql_with_timeout(
    tenant_vn,
    sql: str,
    timeout_sec: float,
    executor: concurrent.futures.Executor,
):
    """Execute SQL and request driver-level cancellation when it times out."""

    query_id = uuid.uuid4().hex
    instance_attrs = getattr(tenant_vn, "__dict__", {})
    cancellable_runner = instance_attrs.get("run_sql_cancellable")
    cancel_sql = instance_attrs.get("cancel_sql")

    if callable(cancellable_runner):
        future = executor.submit(cancellable_runner, sql, query_id)
    else:
        future = executor.submit(tenant_vn.run_sql, sql)

    try:
        return future.result(timeout=float(timeout_sec))
    except concurrent.futures.TimeoutError:
        # This handles queued work. A running Python thread cannot be killed
        # safely, so cancel_sql interrupts its database operation instead.
        future.cancel()
        if callable(cancel_sql):
            try:
                cancel_sql(query_id)
            except Exception:
                # Keep TimeoutError as the public API contract. Cancellation
                # can legitimately race with a query that just completed.
                pass
        raise
