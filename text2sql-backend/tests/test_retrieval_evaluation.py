from services.retrieval_evaluation import evaluate_table_retrieval


def test_table_retrieval_metrics_include_complete_query_recall():
    result = evaluate_table_retrieval([
        {"id": "a", "expected_tables": ["orders"], "retrieved_tables": ["orders", "users"]},
        {"id": "b", "expected_tables": ["orders", "clients"], "retrieved_tables": ["orders", "noise", "clients"]},
    ], ks=(1, 3))

    assert result["metrics"]["1"] == {
        "precision_at_k": 1.0,
        "recall_at_k": 0.75,
        "complete_query_recall_at_k": 0.5,
        "complete_queries": 1,
    }
    assert result["metrics"]["3"]["recall_at_k"] == 1.0
    assert result["metrics"]["3"]["complete_query_recall_at_k"] == 1.0


def test_unranked_retrieval_is_excluded_from_at_k_but_has_set_metrics():
    result = evaluate_table_retrieval([
        {
            "expected_tables": ["orders"],
            "retrieved_tables": ["noise", "orders"],
            "retrieval_is_ranked": False,
        }
    ], ks=(1, 8))

    assert result["metrics"] == {}
    assert result["set_metrics"]["complete_query_recall"] == 1.0
    assert result["unranked_case_count"] == 1
    assert result["warnings"]
