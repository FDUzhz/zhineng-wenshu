from services.streaming import normalize_legacy_event


def test_stage_event_uses_v2_standard_sse_envelope():
    event = normalize_legacy_event(
        {"type": "task", "stage": "retrieval", "status": "running", "msg": "正在检索"},
        seq=3,
        run_id="run_1",
    )

    assert event.kind == "stage"
    assert event.payload()["schema_version"] == 2
    assert event.payload()["data"]["id"] == "retrieval"
    assert event.encode_sse().startswith("id: 3\nevent: stage\ndata: ")


def test_resource_and_terminal_legacy_events_are_normalized():
    resource = normalize_legacy_event(
        {"type": "data_ready", "data": {"title": "查询结果", "artifact_ref": {"id": "art_1"}}},
        seq=4,
        run_id="run_1",
    )
    terminal = normalize_legacy_event(
        {"type": "done", "data": {"title": "完成"}}, seq=5, run_id="run_1"
    )

    assert resource.kind == "resource"
    assert resource.data["resource_type"] == "result"
    assert terminal.kind == "terminal"
    assert terminal.data["status"] == "completed"
