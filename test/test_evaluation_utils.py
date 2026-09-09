from __future__ import annotations

import json

from test_utils import ask_database, ask_result_status, parse_sse_ask_response


def _sse_event(payload: dict, event_name: str | None = None) -> str:
    prefix = f"event: {event_name}\n" if event_name else ""
    return f"{prefix}data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def test_parse_sse_v2_completed_terminal_result() -> None:
    result = {"sql": "SELECT 1", "data": [{"value": "中文"}]}
    body = _sse_event(
        {
            "schema_version": 2,
            "kind": "terminal",
            "data": {"status": "completed", "result": result},
        },
        "terminal",
    )

    assert parse_sse_ask_response(body) == result


def test_parse_sse_v2_failed_terminal() -> None:
    body = _sse_event(
        {
            "schema_version": 2,
            "kind": "terminal",
            "data": {"status": "failed", "message": "生成 SQL 失败"},
        },
        "terminal",
    )

    assert parse_sse_ask_response(body) == {"error": "生成 SQL 失败"}


def test_parse_sse_keeps_legacy_done_compatibility() -> None:
    result = {"sql": "SELECT 2", "data": []}
    body = _sse_event({"type": "done", "data": result})

    assert parse_sse_ask_response(body) == result


def test_parse_sse_ignores_activity_before_terminal() -> None:
    activity = _sse_event(
        {"schema_version": 2, "kind": "stage", "data": {"status": "running"}},
        "stage",
    )
    terminal = _sse_event(
        {
            "schema_version": 2,
            "kind": "terminal",
            "data": {
                "status": "completed",
                "result": {"sql": "SELECT 3", "data": []},
            },
        },
        "terminal",
    )

    assert parse_sse_ask_response(activity + terminal)["sql"] == "SELECT 3"


def test_backend_error_is_not_misclassified_as_no_sql() -> None:
    assert ask_result_status({"error": "SSE 解析失败"}, gt_err=None) == "AI失败"


def test_empty_success_is_classified_as_no_sql() -> None:
    assert ask_result_status({}, gt_err=None) == "AI无SQL输出"


def test_ask_database_preserves_utf8_split_across_network_chunks() -> None:
    body = _sse_event(
        {
            "schema_version": 2,
            "kind": "terminal",
            "data": {
                "status": "completed",
                "result": {"sql": "SELECT '中文'", "data": []},
            },
        },
        "terminal",
    ).encode("utf-8")
    split_at = body.index("中".encode("utf-8")) + 1

    class FakeResponse:
        status_code = 200

        def iter_content(self, chunk_size=None):
            yield body[:split_at]
            yield body[split_at:]

    class FakeSession:
        def post(self, *args, **kwargs):
            return FakeResponse()

    result, _ = ask_database(FakeSession(), "http://backend", {}, "测试")

    assert result["sql"] == "SELECT '中文'"
