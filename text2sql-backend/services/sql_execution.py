"""Cancellable SQL execution helpers."""

from __future__ import annotations

import concurrent.futures
import threading
import time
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


class ExecutionCancelledError(concurrent.futures.CancelledError):
    """Raised when a user interrupts the owning analysis run."""


class ScopedExecutionRegistry:
    """Cancel all SQL executions associated with one durable analysis run."""

    def __init__(self):
        self._active: dict[str, dict[str, Callable[[], None]]] = {}
        self._cancelled_scopes: set[str] = set()
        self._lock = threading.Lock()

    def register(self, scope: str, execution_id: str, callback: Callable[[], None]) -> bool:
        with self._lock:
            if scope in self._cancelled_scopes:
                return False
            self._active.setdefault(scope, {})[execution_id] = callback
            return True

    def unregister(self, scope: str, execution_id: str) -> None:
        with self._lock:
            executions = self._active.get(scope)
            if executions:
                executions.pop(execution_id, None)
                if not executions:
                    self._active.pop(scope, None)

    def cancel_scope(self, scope: str) -> int:
        with self._lock:
            self._cancelled_scopes.add(scope)
            callbacks = list(self._active.get(scope, {}).values())
        for callback in callbacks:
            try:
                callback()
            except Exception:
                pass
        return len(callbacks)

    def clear_scope(self, scope: str) -> None:
        with self._lock:
            self._cancelled_scopes.discard(scope)


SCOPED_EXECUTIONS = ScopedExecutionRegistry()


def cancel_execution_scope(scope: str | None) -> int:
    return SCOPED_EXECUTIONS.cancel_scope(scope) if scope else 0


def clear_execution_scope(scope: str | None) -> None:
    if scope:
        SCOPED_EXECUTIONS.clear_scope(scope)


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
    cancellation_scope: str | None = None,
    cancellation_probe: Callable[[], bool] | None = None,
):
    """Execute SQL and request driver-level cancellation when it times out."""

    query_id = uuid.uuid4().hex
    instance_attrs = getattr(tenant_vn, "__dict__", {})
    cancellable_runner = instance_attrs.get("run_sql_cancellable")
    cancel_sql = instance_attrs.get("cancel_sql")

    future_holder: dict[str, concurrent.futures.Future] = {}
    cancellation_requested = threading.Event()

    def cancel_execution() -> None:
        cancellation_requested.set()
        future = future_holder.get("future")
        if future is not None:
            future.cancel()
        if callable(cancel_sql):
            cancel_sql(query_id)

    if cancellation_scope and not SCOPED_EXECUTIONS.register(cancellation_scope, query_id, cancel_execution):
        cancel_execution()
        raise ExecutionCancelledError("分析已由用户中断")

    try:
        if callable(cancellable_runner):
            future = executor.submit(cancellable_runner, sql, query_id)
        else:
            future = executor.submit(tenant_vn.run_sql, sql)
        future_holder["future"] = future
        deadline = time.monotonic() + float(timeout_sec)
        while True:
            externally_cancelled = False
            if cancellation_probe is not None:
                try:
                    externally_cancelled = bool(cancellation_probe())
                except Exception:
                    # A transient probe failure must not incorrectly cancel a query;
                    # the normal timeout and lease recovery remain active safeguards.
                    externally_cancelled = False
            if cancellation_requested.is_set() or externally_cancelled:
                cancel_execution()
                raise ExecutionCancelledError("分析已由用户中断")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise concurrent.futures.TimeoutError()
            try:
                result = future.result(timeout=min(0.25, remaining))
            except concurrent.futures.TimeoutError:
                if future.done():
                    # Preserve a TimeoutError raised by the database runner itself.
                    return future.result()
                continue
            if cancellation_requested.is_set():
                raise ExecutionCancelledError("分析已由用户中断")
            return result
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
    finally:
        if cancellation_scope:
            SCOPED_EXECUTIONS.unregister(cancellation_scope, query_id)
