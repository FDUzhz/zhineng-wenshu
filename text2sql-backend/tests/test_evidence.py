from types import SimpleNamespace

from services.analysis.evidence import resolve_numeric_evidence


def test_resolves_cell_and_aggregate_evidence():
    artifact = SimpleNamespace(
        id="art_1",
        data_json=[{"区域": "华东", "销售额": 10}, {"区域": "华南", "销售额": 20}],
    )
    evidence = resolve_numeric_evidence("销售额合计为30，最高为20。[结果1]", [artifact])

    assert any(item.get("operation") == "sum" and item.get("field_id") == "销售额" for item in evidence)
    assert any(item.get("kind") == "cell" and item.get("value") == 20 for item in evidence)


def test_resolves_percentage_against_decimal_cell():
    artifact = SimpleNamespace(id="art_2", data_json=[{"转化率": 0.25}])
    evidence = resolve_numeric_evidence("转化率为25%。[结果1]", [artifact])

    assert any(item.get("field_id") == "转化率" and item.get("value") == 0.25 for item in evidence)
