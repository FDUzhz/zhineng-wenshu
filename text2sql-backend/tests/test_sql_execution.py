import concurrent.futures
import threading
import time
from types import SimpleNamespace

import pytest

from services.sql_execution import execute_sql_with_timeout, install_cancellable_runner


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
