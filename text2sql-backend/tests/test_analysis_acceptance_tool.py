import io

from scripts.analysis_acceptance import _iter_sse, _p95


def test_acceptance_sse_parser_preserves_event_id_and_json_payload():
    stream = io.BytesIO(
        b'id: 7\nevent: artifact.ready\ndata: {"type":"data_ready","rows":2}\n\n'
        b'event: heartbeat\ndata: {"type":"heartbeat"}\n\n'
    )

    events = list(_iter_sse(stream))

    assert events[0] == {
        "event": "artifact.ready",
        "id": "7",
        "data": {"type": "data_ready", "rows": 2},
    }
    assert events[1]["event"] == "heartbeat"
    assert events[1]["id"] is None


def test_acceptance_p95_ignores_missing_measurements():
    assert _p95([None, 0.2, 0.5, 1.0]) == 1.0
    assert _p95([None]) is None
