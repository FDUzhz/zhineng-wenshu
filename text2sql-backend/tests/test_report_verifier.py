from types import SimpleNamespace

from services.analysis.report_verifier import build_four_layer_verification


def _summary():
    return {"simple": {"is_sampled": False}, "sub_results": [], "omitted_sub_result_count": 0}


def test_four_layer_verification_never_claims_unknown_units_passed():
    artifact = SimpleNamespace(
        profile_json={"fields": [{"time_range": {"min": "2026-01-01", "max": "2026-01-31"}}], "quality_flags": []},
        is_truncated=False,
    )
    claims = [{"citation_verified": True, "verified": True}]

    result = build_four_layer_verification([artifact], claims, _summary())

    assert [layer["id"] for layer in result["layers"]] == [
        "technical", "data_quality", "business_consistency", "conclusion_evidence",
    ]
    business_checks = {item["id"]: item for item in result["layers"][2]["checks"]}
    assert business_checks["unit_alignment"]["status"] == "not_evaluated"
    assert result["unverified_numeric_claim_count"] == 0


def test_four_layer_verification_flags_time_mismatch_and_missing_evidence():
    artifacts = [
        SimpleNamespace(profile_json={"fields": [{"time_range": {"min": "2026-01-01", "max": "2026-01-31"}}]}, is_truncated=False),
        SimpleNamespace(profile_json={"fields": [{"time_range": {"min": "2025-01-01", "max": "2025-12-31"}}]}, is_truncated=True),
    ]

    result = build_four_layer_verification(
        artifacts,
        [{"citation_verified": False, "verified": False}],
        _summary(),
    )

    assert result["layers"][2]["checks"][0]["status"] == "warning"
    assert result["uncited_numeric_claim_count"] == 1
    assert result["unverified_numeric_claim_count"] == 1
