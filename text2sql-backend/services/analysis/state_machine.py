"""Explicit analysis run state transitions."""

from __future__ import annotations

import datetime

from core.models import AnalysisRun


TERMINAL_RUN_STATUSES = {"COMPLETED", "COMPLETED_DATA_ONLY", "INTERRUPTED", "CANCELLED", "FAILED", "RECOVERY_REQUIRED"}

RUN_TRANSITIONS = {
    "CREATED": {"DISCOVERING_SOURCES", "PLANNING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "DISCOVERING_SOURCES": {"PLANNING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "PLANNING": {"PLAN_READY", "INTERRUPTING", "CANCELLING", "FAILED"},
    "PLAN_READY": {"EXECUTING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "EXECUTING": {"DATA_READY", "WAITING_REASONING", "REASONING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "DATA_READY": {"EXECUTING", "WAITING_REASONING", "REASONING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "WAITING_REASONING": {"REASONING", "COMPLETED_DATA_ONLY", "INTERRUPTING", "CANCELLING", "FAILED"},
    "REASONING": {"REPLANNING", "VERIFYING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "REPLANNING": {"EXECUTING", "INTERRUPTING", "CANCELLING", "FAILED"},
    "VERIFYING": {"COMPLETED", "INTERRUPTING", "CANCELLING", "FAILED"},
    "INTERRUPTING": {"INTERRUPTED"},
    "CANCELLING": {"CANCELLED"},
}


class InvalidRunTransition(ValueError):
    pass


def transition_run(run: AnalysisRun, target: str) -> None:
    current = run.status
    if current == target:
        return
    if target not in RUN_TRANSITIONS.get(current, set()):
        raise InvalidRunTransition(f"不允许将分析运行从 {current} 转换为 {target}")
    now = datetime.datetime.utcnow()
    run.status = target
    run.updated_at = now
    if not run.started_at and target not in {"CREATED"}:
        run.started_at = now
    if target in TERMINAL_RUN_STATUSES:
        run.finished_at = now
