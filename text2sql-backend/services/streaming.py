"""Shared SSE protocol for answer and analysis streams.

The public wire format is deliberately small: stage, resource, activity,
delta, terminal and heartbeat.  Legacy producers can be normalized during the
migration so callers do not need to change all at once.
"""

from __future__ import annotations

import asyncio
import datetime
import json
from dataclasses import dataclass
from typing import Any


SCHEMA_VERSION = 2

_RESOURCE_TYPES = {
    "sources_discovered": "source_collection",
    "source_preview_ready": "source_preview",
    "sources_verified": "source_collection",
    "analysis_plan": "analysis_plan",
    "data_ready": "result",
    "subtask_result": "subtask",
    "adaptive_result": "adaptive_result",
}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class StreamEvent:
    """Versioned, transport-neutral event emitted to an SSE client."""

    kind: str
    data: dict[str, Any]
    seq: int
    run_id: str | None = None
    occurred_at: str = ""

    def payload(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "seq": self.seq,
            "kind": self.kind,
            "occurred_at": self.occurred_at or _now(),
            "data": self.data,
        }

    def encode_sse(self) -> str:
        return (
            f"id: {self.seq}\n"
            f"event: {self.kind}\n"
            f"data: {json.dumps(self.payload(), ensure_ascii=False, default=str)}\n\n"
        )


def normalize_legacy_event(event: dict, *, seq: int, run_id: str | None = None) -> StreamEvent:
    """Convert the existing in-process event shapes to the v2 protocol."""
    event_type = str(event.get("type") or "activity")
    if event_type in {"progress", "task"}:
        return StreamEvent("stage", {
            "id": event.get("stage") or "working",
            "status": event.get("status") or "running",
            "message": event.get("msg") or event.get("message") or "",
            "detail": event.get("detail") or {},
        }, seq, run_id)
    if event_type in _RESOURCE_TYPES:
        payload = event.get("data") or {}
        resource_id = (
            payload.get("id")
            or payload.get("source_id")
            or payload.get("run_id")
            or event_type
        )
        return StreamEvent("resource", {
            "resource_type": _RESOURCE_TYPES[event_type],
            "id": str(resource_id),
            "status": payload.get("status") or "ready",
            "payload": payload,
            "legacy_type": event_type,
        }, seq, run_id)
    if event_type == "agent_trajectory":
        return StreamEvent("activity", {
            "category": "trajectory",
            "message": (event.get("data") or {}).get("next_step") or "Agent 正在分析…",
            "payload": event.get("data") or {},
            "legacy_type": event_type,
        }, seq, run_id)
    if event_type == "analysis_decision":
        return StreamEvent("activity", {
            "category": "decision",
            "message": (event.get("data") or {}).get("message") or "正在决定下一步分析…",
            "payload": event.get("data") or {},
            "legacy_type": event_type,
        }, seq, run_id)
    if event_type == "done":
        return StreamEvent("terminal", {
            "status": "completed",
            "result": event.get("data") or {},
        }, seq, run_id)
    if event_type == "error":
        return StreamEvent("terminal", {
            "status": "failed",
            "message": event.get("msg") or event.get("message") or "执行失败",
        }, seq, run_id)
    if event_type == "heartbeat":
        return StreamEvent("heartbeat", event.get("data") or {}, seq, run_id)
    return StreamEvent("activity", {
        "category": event_type,
        "message": event.get("msg") or event.get("message") or "",
        "payload": event.get("data") or {},
        "legacy_type": event_type,
    }, seq, run_id)


async def stream_queue_events(
    queue: asyncio.Queue,
    *,
    run_id: str | None = None,
    heartbeat_interval: float = 10.0,
):
    """Encode queued legacy events while keeping an idle SSE connection alive.

    Source selection and LLM calls can legitimately be silent for longer than a
    reverse proxy's idle timeout.  A protocol heartbeat prevents that proxy from
    closing an otherwise healthy answer stream.
    """
    event_seq = 0
    while True:
        try:
            legacy_event = await asyncio.wait_for(
                queue.get(), timeout=heartbeat_interval
            )
        except asyncio.TimeoutError:
            legacy_event = {
                "type": "heartbeat",
                "data": {"message": "AI 仍在处理请求…"},
            }

        event_seq += 1
        event = normalize_legacy_event(
            legacy_event, seq=event_seq, run_id=run_id
        )
        yield event.encode_sse()
        if event.kind == "terminal":
            break
