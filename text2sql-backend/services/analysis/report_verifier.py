"""Deterministic four-layer verification for persisted analysis reports."""

from __future__ import annotations


def _check(check_id: str, label: str, status: str, detail: str) -> dict:
    return {"id": check_id, "label": label, "status": status, "detail": detail}


def _time_ranges(artifacts: list) -> list[tuple[str, str]]:
    ranges = []
    for artifact in artifacts:
        for field in (artifact.profile_json or {}).get("fields") or []:
            time_range = field.get("time_range")
            if time_range and time_range.get("min") and time_range.get("max"):
                ranges.append((str(time_range["min"]), str(time_range["max"])))
    return ranges


def build_four_layer_verification(artifacts: list, claims: list, input_summary: dict) -> dict:
    artifact_count = len(artifacts)
    profiles = [artifact.profile_json or {} for artifact in artifacts]
    profiled_count = sum(1 for profile in profiles if profile.get("profiled_at"))
    quality_flags = [flag for profile in profiles for flag in profile.get("quality_flags") or []]
    warning_flags = [flag for flag in quality_flags if flag.get("severity") == "warning"]
    time_ranges = _time_ranges(artifacts)
    unique_ranges = sorted(set(time_ranges))
    uncited = sum(1 for claim in claims if not claim.get("citation_verified"))
    unverified = sum(1 for claim in claims if not claim.get("verified"))

    technical = [
        _check("artifact_materialized", "结果物化", "passed" if artifact_count else "failed",
               f"已持久化 {artifact_count} 个可追溯数据结果。" if artifact_count else "没有可核验的数据结果。"),
        _check("truncation_disclosed", "截断状态", "warning" if any(a.is_truncated for a in artifacts) else "passed",
               "部分结果已截断，报告必须降级措辞。" if any(a.is_truncated for a in artifacts) else "未发现结果截断。"),
    ]
    data_quality = [
        _check("profile_complete", "数据画像", "passed" if profiled_count == artifact_count else "warning",
               f"已检查 {profiled_count}/{artifact_count} 个结果的类型、空值、重复、分布和时间范围。"),
        _check("quality_flags", "质量异常", "warning" if warning_flags else "passed",
               f"发现 {len(warning_flags)} 个需要披露的质量问题。" if warning_flags else "未发现阻断性数据质量问题。"),
    ]
    if len(time_ranges) < 2:
        time_check = _check("time_alignment", "时间范围一致性", "not_applicable", "可比较的时间范围少于两个。")
    else:
        time_check = _check("time_alignment", "时间范围一致性", "passed" if len(unique_ranges) == 1 else "warning",
                            "各结果时间范围一致。" if len(unique_ranges) == 1 else f"发现 {len(unique_ranges)} 组不同时间范围，跨表比较需谨慎。")
    business = [
        time_check,
        _check("unit_alignment", "币种与单位", "not_evaluated", "当前数据结果未提供结构化单位元数据，系统不伪造通过结论。"),
        _check("grain_alignment", "统计粒度", "not_evaluated", "未获得可程序比较的结构化粒度元数据。"),
    ]
    evidence = [
        _check("claim_citations", "结论引用", "passed" if not uncited else "failed",
               "所有数字结论均引用了数据结果。" if not uncited else f"有 {uncited} 条数字结论未引用结果。"),
        _check("claim_recalculation", "程序复算", "passed" if not unverified else "failed",
               "所有数字结论均定位到单元格或可重算聚合。" if not unverified else f"有 {unverified} 条数字结论无法程序复算。"),
    ]
    return {
        "layers": [
            {"id": "technical", "label": "技术核验", "checks": technical},
            {"id": "data_quality", "label": "数据质量核验", "checks": data_quality},
            {"id": "business_consistency", "label": "业务一致性核验", "checks": business},
            {"id": "conclusion_evidence", "label": "结论证据核验", "checks": evidence},
        ],
        "grounded_artifact_count": artifact_count,
        "sampled": bool(input_summary["simple"]["is_sampled"] or any(
            item.get("is_sampled") for item in input_summary["sub_results"]
        )),
        "omitted_sub_result_count": input_summary["omitted_sub_result_count"],
        "numeric_claim_count": len(claims),
        "uncited_numeric_claim_count": uncited,
        "unverified_numeric_claim_count": unverified,
    }
