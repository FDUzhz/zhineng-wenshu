from services.analysis.telemetry import increment, observe, prometheus_lines, snapshot


def test_analysis_metrics_expose_counters_and_ttfa():
    before = snapshot()["counters"]["analysis_runs_created_total"]
    increment("analysis_runs_created_total")
    observe("analysis_time_to_first_artifact_seconds", 1.25)
    metrics = "\n".join(prometheus_lines(123))

    assert snapshot()["counters"]["analysis_runs_created_total"] == before + 1
    assert "analysis_runs_created_total" in metrics
    assert "analysis_time_to_first_artifact_seconds_count" in metrics
