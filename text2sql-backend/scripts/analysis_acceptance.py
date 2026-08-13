#!/usr/bin/env python3
"""Black-box acceptance runner for the user-visible analysis workflow.

Examples:
  ANALYSIS_TOKEN=... python scripts/analysis_acceptance.py load \
    --base-url http://127.0.0.1:8080 --db-id demo --question "统计各区域销售" --concurrency 5
  ANALYSIS_TOKEN=... python scripts/analysis_acceptance.py interrupt \
    --base-url http://127.0.0.1:8080 --db-id demo --question "分析销售下降原因"

The script never prints tokens and only creates analysis runs owned by the supplied user.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import statistics
import sys
import threading
import time
import uuid
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _request(base_url, token, method, path, payload=None, timeout=180):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = Request(
        f"{base_url.rstrip('/')}{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    return urlopen(request, timeout=timeout)


def _json_request(base_url, token, method, path, payload=None, timeout=30):
    with _request(base_url, token, method, path, payload, timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _iter_sse(response):
    event_name = None
    data_lines = []
    event_id = None
    for raw in response:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data_lines:
                raw_data = "\n".join(data_lines)
                try:
                    data = json.loads(raw_data)
                except json.JSONDecodeError:
                    data = raw_data
                yield {"event": event_name, "id": event_id, "data": data}
            event_name, data_lines, event_id = None, [], None
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if data_lines:
        raw_data = "\n".join(data_lines)
        try:
            data = json.loads(raw_data)
        except json.JSONDecodeError:
            data = raw_data
        yield {"event": event_name, "id": event_id, "data": data}


def _create_run(args, token, suffix):
    return _json_request(args.base_url, token, "POST", "/api/analysis-runs", {
        "session_id": f"acceptance-{suffix}",
        "db_id": args.db_id,
        "question": args.question,
        "reasoning_mode": "auto",
        "idempotency_key": f"acceptance-{suffix}",
    })


def _execute_run(args, token, index):
    suffix = f"{int(time.time())}-{index}-{uuid.uuid4().hex[:8]}"
    run = _create_run(args, token, suffix)
    run_id = run["run_id"]
    started = time.monotonic()
    first_feedback = None
    first_data = None
    event_types = []
    with _request(args.base_url, token, "POST", "/api/ask", {
        "query": args.question,
        "db_id": args.db_id,
        "history": [],
        "force_refresh": True,
        "analysis_run_id": run_id,
    }, args.request_timeout) as response:
        for event in _iter_sse(response):
            payload = event["data"] if isinstance(event["data"], dict) else {}
            event_type = payload.get("type") or event.get("event") or "message"
            event_types.append(event_type)
            elapsed = time.monotonic() - started
            if first_feedback is None and event_type in {
                "progress", "task", "sources_discovered", "analysis_plan", "heartbeat"
            }:
                first_feedback = elapsed
            if first_data is None and event_type in {"data_ready", "subtask_result", "adaptive_result"}:
                first_data = elapsed
    duration = time.monotonic() - started
    snapshot = _json_request(args.base_url, token, "GET", f"/api/analysis-runs/{run_id}")
    return {
        "run_id": run_id,
        "status": snapshot.get("status"),
        "first_feedback_seconds": first_feedback,
        "first_data_seconds": first_data,
        "duration_seconds": duration,
        "artifact_count": len(snapshot.get("artifacts") or []),
        "event_types": event_types,
    }


def _replay_events(args, token, run_id):
    def read(after_seq):
        query = urlencode({"after_seq": after_seq})
        with _request(args.base_url, token, "GET", f"/api/analysis-runs/{run_id}/events?{query}") as response:
            return [item for item in _iter_sse(response) if item.get("id")]

    all_events = read(0)
    seqs = [int(item["id"]) for item in all_events]
    if seqs != sorted(set(seqs)):
        raise AssertionError(f"run {run_id}: event seq is duplicated or out of order")
    if len(seqs) > 1:
        pivot = seqs[len(seqs) // 2 - 1]
        resumed = [int(item["id"]) for item in read(pivot)]
        expected = [seq for seq in seqs if seq > pivot]
        if resumed != expected:
            raise AssertionError(f"run {run_id}: replay suffix mismatch after seq {pivot}")
    return len(seqs)


def _assert_cross_tenant_hidden(args, run_id):
    secondary = os.getenv(args.secondary_token_env, "").strip()
    if not secondary:
        return "skipped (secondary token not supplied)"
    try:
        _json_request(args.base_url, secondary, "GET", f"/api/analysis-runs/{run_id}")
    except HTTPError as exc:
        if exc.code == 404:
            return "passed"
        raise AssertionError(f"cross-tenant request returned HTTP {exc.code}, expected 404") from exc
    raise AssertionError("secondary tenant could read another user's analysis run")


def run_load(args, token):
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(_execute_run, args, token, index) for index in range(args.runs)]
        results = [future.result() for future in concurrent.futures.as_completed(futures)]
    failures = []
    for result in results:
        if result["first_feedback_seconds"] is None or result["first_feedback_seconds"] > args.feedback_sla:
            failures.append(f'{result["run_id"]}: first feedback SLA failed')
        if result["first_data_seconds"] is None or result["first_data_seconds"] > args.data_sla:
            failures.append(f'{result["run_id"]}: first data SLA failed')
        if result["status"] not in {"COMPLETED", "COMPLETED_DATA_ONLY"}:
            failures.append(f'{result["run_id"]}: terminal status is {result["status"]}')
        result["replayed_event_count"] = _replay_events(args, token, result["run_id"])
    first_run = results[0]
    report = {
        "runs": len(results),
        "concurrency": args.concurrency,
        "first_feedback_p95_seconds": _p95([item["first_feedback_seconds"] for item in results]),
        "first_data_p95_seconds": _p95([item["first_data_seconds"] for item in results]),
        "duration_p95_seconds": _p95([item["duration_seconds"] for item in results]),
        "duration_mean_seconds": statistics.fmean(item["duration_seconds"] for item in results),
        "cross_tenant_isolation": _assert_cross_tenant_hidden(args, first_run["run_id"]),
        "failures": failures,
        "results": results,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if failures else 0


def _p95(values):
    clean = sorted(value for value in values if value is not None)
    if not clean:
        return None
    return clean[min(len(clean) - 1, int(len(clean) * 0.95))]


def run_interrupt(args, token):
    suffix = f"interrupt-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    run = _create_run(args, token, suffix)
    run_id = run["run_id"]
    outcome = {}

    def execute():
        try:
            outcome["result"] = _execute_existing(args, token, run_id)
        except Exception as exc:  # surfaced in the final report without leaking credentials
            outcome["error"] = str(exc)

    worker = threading.Thread(target=execute, daemon=True)
    worker.start()
    deadline = time.monotonic() + args.interrupt_wait
    while time.monotonic() < deadline:
        snapshot = _json_request(args.base_url, token, "GET", f"/api/analysis-runs/{run_id}")
        if snapshot.get("sources") or snapshot.get("steps") or snapshot.get("artifacts"):
            break
        time.sleep(0.2)
    interrupt = _json_request(args.base_url, token, "POST", f"/api/analysis-runs/{run_id}/interrupt", {
        "reason": "自动化验收：验证人工中断与已完成结果保留",
        "rejected_source_ids": [],
    })
    worker.join(timeout=args.request_timeout)
    snapshot = _json_request(args.base_url, token, "GET", f"/api/analysis-runs/{run_id}")
    passed = snapshot.get("status") in {"INTERRUPTED", "CANCELLED"}
    report = {
        "run_id": run_id,
        "interrupt_response": interrupt,
        "final_status": snapshot.get("status"),
        "preserved_artifact_count": len(snapshot.get("artifacts") or []),
        "executor_error": outcome.get("error"),
        "passed": passed,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


def run_lifecycle(args, token):
    """Verify durable APIs without requiring an LLM or connected data source."""
    suffix = f"lifecycle-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    run = _create_run(args, token, suffix)
    run_id = run["run_id"]
    session_id = f"acceptance-{suffix}"
    discovered = _json_request(
        args.base_url, token, "GET",
        f"/api/analysis-runs?{urlencode({'session_id': session_id, 'limit': 10})}",
    )
    if run_id not in {item.get("run_id") for item in discovered}:
        raise AssertionError("new run was not discoverable by session")
    interrupt = _json_request(args.base_url, token, "POST", f"/api/analysis-runs/{run_id}/interrupt", {
        "reason": "自动化验收：持久化运行生命周期",
        "rejected_source_ids": [],
    })
    snapshot = _json_request(args.base_url, token, "GET", f"/api/analysis-runs/{run_id}")
    replayed_event_count = _replay_events(args, token, run_id)
    passed = interrupt.get("status") == "INTERRUPTED" and snapshot.get("status") == "INTERRUPTED" and replayed_event_count >= 3
    report = {
        "run_id": run_id,
        "session_discovery": "passed",
        "final_status": snapshot.get("status"),
        "replayed_event_count": replayed_event_count,
        "passed": passed,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


def _execute_existing(args, token, run_id):
    with _request(args.base_url, token, "POST", "/api/ask", {
        "query": args.question, "db_id": args.db_id, "history": [],
        "force_refresh": True, "analysis_run_id": run_id,
    }, args.request_timeout) as response:
        return [item for item in _iter_sse(response)]


def parse_args():
    parser = argparse.ArgumentParser(description="Analysis workflow black-box acceptance")
    parser.add_argument("mode", choices=["load", "interrupt", "lifecycle"])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--db-id", required=True)
    parser.add_argument("--question", required=True)
    parser.add_argument("--token-env", default="ANALYSIS_TOKEN")
    parser.add_argument("--secondary-token-env", default="ANALYSIS_SECONDARY_TOKEN")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--feedback-sla", type=float, default=2.0)
    parser.add_argument("--data-sla", type=float, default=30.0)
    parser.add_argument("--request-timeout", type=float, default=180.0)
    parser.add_argument("--interrupt-wait", type=float, default=10.0)
    return parser.parse_args()


def main():
    args = parse_args()
    token = os.getenv(args.token_env, "").strip()
    if not token:
        print(f"missing token environment variable: {args.token_env}", file=sys.stderr)
        return 2
    if args.runs < 1 or args.concurrency < 1:
        print("runs and concurrency must be positive", file=sys.stderr)
        return 2
    if args.mode == "load":
        return run_load(args, token)
    if args.mode == "interrupt":
        return run_interrupt(args, token)
    return run_lifecycle(args, token)


if __name__ == "__main__":
    raise SystemExit(main())
