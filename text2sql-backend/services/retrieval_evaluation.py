"""Offline metrics for table-retrieval evaluation datasets."""

from __future__ import annotations


def normalize_table_name(value: str) -> str:
    return str(value or "").strip().strip("`\"[]").lower().split(".")[-1].strip("`\"[]")


def evaluate_table_retrieval(cases: list[dict], ks: tuple[int, ...] = (1, 3, 5, 8)) -> dict:
    """Compute macro Recall@K, Precision@K and complete-query recall.

    Each case must contain ``expected_tables`` and ordered ``retrieved_tables``.
    Cases without expected tables are rejected because they cannot produce a
    meaningful denominator.
    """
    normalized_cases = []
    for index, case in enumerate(cases or []):
        expected = {
            normalize_table_name(item) for item in case.get("expected_tables", [])
            if normalize_table_name(item)
        }
        retrieved = []
        seen = set()
        for item in case.get("retrieved_tables", []):
            name = normalize_table_name(item)
            if name and name not in seen:
                seen.add(name)
                retrieved.append(name)
        if not expected:
            raise ValueError(f"评测样本 {index + 1} 缺少 expected_tables")
        normalized_cases.append({
            "id": case.get("id") or case.get("question") or str(index + 1),
            "question": case.get("question") or "",
            "expected": expected,
            "retrieved": retrieved,
            "retrieval_is_ranked": case.get("retrieval_is_ranked", True) is not False,
        })
    if not normalized_cases:
        raise ValueError("评测集不能为空")

    ranked_cases = [case for case in normalized_cases if case["retrieval_is_ranked"]]
    metrics = {}
    for raw_k in sorted(set(ks)):
        k = max(1, int(raw_k))
        precisions = []
        recalls = []
        complete = 0
        for case in ranked_cases:
            top = case["retrieved"][:k]
            hits = case["expected"].intersection(top)
            precisions.append(len(hits) / k)
            recalls.append(len(hits) / len(case["expected"]))
            complete += int(case["expected"].issubset(top))
        if not ranked_cases:
            continue
        metrics[str(k)] = {
            "precision_at_k": round(sum(precisions) / len(ranked_cases), 4),
            "recall_at_k": round(sum(recalls) / len(ranked_cases), 4),
            "complete_query_recall_at_k": round(complete / len(ranked_cases), 4),
            "complete_queries": complete,
        }

    set_precisions = []
    set_recalls = []
    set_complete = 0
    total_hits = total_expected = total_retrieved = 0
    for case in normalized_cases:
        hits = case["expected"].intersection(case["retrieved"])
        set_precisions.append(len(hits) / len(case["retrieved"]) if case["retrieved"] else 0.0)
        set_recalls.append(len(hits) / len(case["expected"]))
        set_complete += int(case["expected"].issubset(case["retrieved"]))
        total_hits += len(hits)
        total_expected += len(case["expected"])
        total_retrieved += len(case["retrieved"])
    set_metrics = {
        "macro_precision": round(sum(set_precisions) / len(normalized_cases), 4),
        "macro_recall": round(sum(set_recalls) / len(normalized_cases), 4),
        "complete_query_recall": round(set_complete / len(normalized_cases), 4),
        "complete_queries": set_complete,
        "micro_precision": round(total_hits / total_retrieved, 4) if total_retrieved else 0.0,
        "micro_recall": round(total_hits / total_expected, 4) if total_expected else 0.0,
    }

    max_k = max(max(1, int(k)) for k in ks)
    failures = []
    for case in normalized_cases:
        evaluated = case["retrieved"][:max_k] if case["retrieval_is_ranked"] else case["retrieved"]
        missing = sorted(case["expected"] - set(evaluated))
        if missing:
            failures.append({
                "id": case["id"], "question": case["question"], "missing_tables": missing,
                "retrieved_tables": evaluated,
            })
    return {
        "case_count": len(normalized_cases),
        "ranked_case_count": len(ranked_cases),
        "unranked_case_count": len(normalized_cases) - len(ranked_cases),
        "metrics": metrics,
        "set_metrics": set_metrics,
        "warnings": ([
            "未排名样本只计算集合召回指标，不参与 @K 计算。"
        ] if len(ranked_cases) < len(normalized_cases) else []),
        "failed_complete_recall_at_max_k": failures,
    }
