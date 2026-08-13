from services.analysis.artifact_profiler import profile_artifact_rows, recommend_next_action


def test_profile_numeric_and_quality_flags():
    rows = [{"区域": "华东", "销售额": 10}, {"区域": None, "销售额": 20}]
    schema = [
        {"field_id": "区域", "label": "区域", "logical_type": "text"},
        {"field_id": "销售额", "label": "销售额", "logical_type": "number"},
    ]
    profile = profile_artifact_rows(rows, schema, is_truncated=True)

    assert profile["fields"][0]["null_ratio"] == 0.5
    assert profile["fields"][1]["numeric"]["avg"] == 15
    assert profile["fields"][1]["numeric"]["p50"] == 15
    assert profile["fields"][0]["top_values"] == [{"value": "华东", "count": 1}]
    assert recommend_next_action(profile)["action"] == "offer_filter_or_supplement"


def test_empty_result_recommends_adjustment():
    profile = profile_artifact_rows([], [], False)
    assert recommend_next_action(profile)["action"] == "clarify_or_adjust"


def test_profile_time_range_top_values_and_duplicate_rows():
    rows = [
        {"日期": "2026-01-01", "区域": "华东"},
        {"日期": "2026-01-01", "区域": "华东"},
        {"日期": "2026-01-03", "区域": "华南"},
    ]
    schema = [
        {"field_id": "日期", "logical_type": "datetime"},
        {"field_id": "区域", "logical_type": "text"},
    ]

    profile = profile_artifact_rows(rows, schema)

    assert profile["duplicate_row_count"] == 1
    assert profile["fields"][0]["time_range"] == {
        "min": "2026-01-01T00:00:00",
        "max": "2026-01-03T00:00:00",
    }
    assert profile["fields"][1]["top_values"][0] == {"value": "华东", "count": 2}
    assert any(flag["code"] == "duplicate_rows" for flag in profile["quality_flags"])


def test_profile_flags_all_zero_and_numeric_type_mismatch():
    profile = profile_artifact_rows(
        [{"指标": 0}, {"指标": "异常"}, {"指标": 0}],
        [{"field_id": "指标", "logical_type": "number"}],
    )

    codes = {flag["code"] for flag in profile["quality_flags"]}
    assert {"all_zero", "type_mismatch"} <= codes
