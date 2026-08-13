import concurrent.futures
import threading
import time
from types import SimpleNamespace

import pytest

from services.sql_execution import (
    ExecutionCancelledError,
    cancel_execution_scope,
    clear_execution_scope,
    execute_sql_with_timeout,
    install_cancellable_runner,
)


def test_execute_sql_with_timeout_returns_successful_result():
    vn = SimpleNamespace()
    install_cancellable_runner(vn, lambda sql, query_id, register_cancel: {"sql": sql, "id": query_id})

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        result = execute_sql_with_timeout(vn, "SELECT 1", 1, executor)

    assert result["sql"] == "SELECT 1"
    assert result["id"]


def test_execute_sql_with_timeout_invokes_driver_cancellation():
    cancelled = threading.Event()

    def execute(_sql, _query_id, register_cancel):
        register_cancel(cancelled.set)
        cancelled.wait(timeout=1)
        return None

    vn = SimpleNamespace()
    install_cancellable_runner(vn, execute)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        with pytest.raises(concurrent.futures.TimeoutError):
            execute_sql_with_timeout(vn, "SELECT slow", 0.01, executor)

    assert cancelled.is_set()


def test_cancellation_requested_before_connection_registration_is_not_lost():
    cancelled = threading.Event()

    def execute(_sql, _query_id, register_cancel):
        time.sleep(0.03)
        register_cancel(cancelled.set)
        return None

    vn = SimpleNamespace()
    install_cancellable_runner(vn, execute)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        with pytest.raises(concurrent.futures.TimeoutError):
            execute_sql_with_timeout(vn, "SELECT queued", 0.005, executor)

    assert cancelled.is_set()


def test_sqlite_runner_interrupts_a_running_query(tmp_path):
    from routers.database import _configure_sqlite_runner

    vn = SimpleNamespace()
    _configure_sqlite_runner(vn, str(tmp_path / "cancel.sqlite"))
    slow_sql = """
        WITH RECURSIVE counter(x) AS (
            VALUES(0)
            UNION ALL
            SELECT x + 1 FROM counter WHERE x < 100000000
        )
        SELECT SUM(x) FROM counter
    """

    started = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        with pytest.raises(concurrent.futures.TimeoutError):
            execute_sql_with_timeout(vn, slow_sql, 0.01, executor)

    assert time.monotonic() - started < 1


def test_scoped_execution_can_be_interrupted_before_start():
    vn = SimpleNamespace(run_sql=lambda _sql: None)
    scope = "run_interrupted"
    cancel_execution_scope(scope)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            with pytest.raises(ExecutionCancelledError):
                execute_sql_with_timeout(vn, "SELECT 1", 1, executor, cancellation_scope=scope)
    finally:
        clear_execution_scope(scope)


def test_scoped_execution_invokes_driver_cancel():
    cancelled = threading.Event()
    started = threading.Event()

    def execute(_sql, _query_id, register_cancel):
        register_cancel(cancelled.set)
        started.set()
        cancelled.wait(timeout=1)
        return None

    vn = SimpleNamespace()
    install_cancellable_runner(vn, execute)
    scope = "run_active"
    clear_execution_scope(scope)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        outer = executor.submit(execute_sql_with_timeout, vn, "SELECT slow", 2, executor, scope)
        assert started.wait(timeout=1)
        assert cancel_execution_scope(scope) == 1
        with pytest.raises(ExecutionCancelledError):
            outer.result(timeout=1)
    assert cancelled.is_set()
    clear_execution_scope(scope)


def test_persisted_cancellation_probe_interrupts_driver_from_another_worker():
    cancelled = threading.Event()
    persisted_interrupt = threading.Event()
    started = threading.Event()

    def execute(_sql, _query_id, register_cancel):
        register_cancel(cancelled.set)
        started.set()
        cancelled.wait(timeout=2)
        return None

    vn = SimpleNamespace()
    install_cancellable_runner(vn, execute)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        outer = executor.submit(
            execute_sql_with_timeout,
            vn,
            "SELECT slow",
            2,
            executor,
            "run_cross_worker",
            persisted_interrupt.is_set,
        )
        assert started.wait(timeout=1)
        persisted_interrupt.set()
        with pytest.raises(ExecutionCancelledError):
            outer.result(timeout=1)
    assert cancelled.is_set()
    clear_execution_scope("run_cross_worker")
