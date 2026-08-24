from services.analysis_formatter import (
    MAX_ROWS_PER_SUB_RESULT,
    MAX_SIMPLE_ROWS,
    build_analysis_prompt,
    normalize_analysis_inputs,
)


def test_simple_analysis_is_bounded_and_reports_sampling():
    rows = [{"value": i} for i in range(MAX_SIMPLE_ROWS + 5)]

    normalized = normalize_analysis_inputs(rows, [])

    assert len(normalized["simple"]["data"]) == MAX_SIMPLE_ROWS
    assert normalized["simple"]["row_count"] == MAX_SIMPLE_ROWS + 5
    assert normalized["simple"]["is_sampled"] is True


def test_complex_analysis_keeps_each_result_and_excludes_operational_fields():
    sub_results = [
        {
            "id": 1,
            "title": "区域销售",
            "query": "按区域统计销售额",
            "data": [{"region": "华东", "sales": i} for i in range(MAX_ROWS_PER_SUB_RESULT + 1)],
            "sql": "SELECT secret FROM physical_table",
            "sql_generation_prompt": "internal",
        },
        {"id": 2, "title": "失败结果", "data": [], "error": "physical database exception"},
    ]

    prompt, normalized = build_analysis_prompt("分析销售", [], sub_results)

    assert len(normalized["sub_results"]) == 2
    assert len(normalized["sub_results"][0]["data"]) == MAX_ROWS_PER_SUB_RESULT
    assert normalized["sub_results"][0]["is_sampled"] is True
    assert normalized["sub_results"][1]["status"] == "failed"
    assert "区域销售" in prompt
    assert "physical_table" not in prompt
    assert "physical database exception" not in prompt


def test_prompt_requires_structured_report_sections():
    prompt, _ = build_analysis_prompt("分析销售", [{"sales": 10}], [])

    for section in ("核心结论", "数据列表", "详细分析", "数据限制", "建议行动"):
        assert section in prompt


def test_compact_prompt_limits_automatic_report_shape():
    prompt, _ = build_analysis_prompt("分析销售", [{"sales": 10}], [], compact=True)

    for section in ("核心结论", "关键发现", "限制与建议"):
        assert section in prompt
    assert "全文不超过 650 个中文字符" in prompt
    assert "数据列表" not in prompt
