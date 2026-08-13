"""Low-cardinality in-process metrics for the analysis experience."""

from __future__ import annotations

import threading


_lock = threading.Lock()
_counters = {
    "analysis_runs_created_total": 0,
    "analysis_runs_completed_total": 0,
    "analysis_runs_failed_total": 0,
    "analysis_runs_interrupted_total": 0,
    "analysis_filters_applied_total": 0,
    "analysis_adaptive_followups_total": 0,
    "analysis_reports_completed_total": 0,
}
_observations = {
    "analysis_time_to_first_artifact_seconds": [],
    "analysis_run_duration_seconds": [],
    "analysis_report_duration_seconds": [],
}


def increment(name: str, value: int = 1) -> None:
    with _lock:
        _counters[name] = int(_counters.get(name, 0)) + value


def observe(name: str, seconds: float) -> None:
    if seconds < 0:
        return
    with _lock:
        values = _observations.setdefault(name, [])
        values.append(float(seconds))
        if len(values) > 1000:
            del values[:-1000]


def snapshot() -> dict:
    with _lock:
        return {
            "counters": dict(_counters),
            "observations": {key: list(values) for key, values in _observations.items()},
        }


def prometheus_lines(timestamp_ms: int) -> list[str]:
    metrics = snapshot()
    lines = []
    for name, value in metrics["counters"].items():
        lines.extend([f"# TYPE {name} counter", f"{name} {value} {timestamp_ms}"])
    for name, values in metrics["observations"].items():
        lines.append(f"# TYPE {name} summary")
        lines.append(f"{name}_count {len(values)} {timestamp_ms}")
        lines.append(f"{name}_sum {sum(values):.6f} {timestamp_ms}")
        if values:
            ordered = sorted(values)
            p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
            lines.append(f'{name}{{quantile="0.95"}} {p95:.6f} {timestamp_ms}')
    return lines
