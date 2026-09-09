"""Shared helpers for TEXT2SQL batch evaluation."""

from __future__ import annotations

import codecs
import json
import re
from collections import Counter
from typing import Any


def normalize_customer_id(customer_id: str | int | None) -> str | None:
    if customer_id is None:
        return None
    raw = str(customer_id).strip()
    if not raw:
        return None
    if raw.lower().startswith("cust_") and len(raw) > 5:
        return raw[5:]
    return raw


def bind_sql_params(
    sql: str,
    customer_id: str | int | None,
    extra_params: list[Any] | None = None,
) -> str:
    """Replace CustomerId placeholders and bind remaining `?` in order."""
    bound = sql
    normalized = normalize_customer_id(customer_id)
    if normalized is not None:
        bound = re.sub(
            r"CustomerId\s*=\s*\?",
            f"CustomerId = '{normalized}'",
            bound,
            flags=re.IGNORECASE,
        )

    if extra_params:
        for value in extra_params:
            bound = bound.replace("?", str(value), 1)
    return bound


def parse_sse_ask_response(response_text: str) -> dict[str, Any]:
    """Parse legacy and v2 SSE bodies and return the terminal result payload."""
    last_done: dict[str, Any] | None = None
    last_error: str | None = None

    # An SSE event may contain multiple ``data:`` lines. Parsing complete
    # event blocks also avoids treating an activity event as terminal output.
    for block in re.split(r"\r?\n\r?\n", response_text):
        data_lines = [
            line[5:].lstrip(" ")
            for line in block.splitlines()
            if line.startswith("data:")
        ]
        if not data_lines:
            continue
        try:
            event = json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        # Legacy protocol: {"type": "done", "data": {...}}
        event_type = event.get("type")
        if event_type == "done":
            last_done = event.get("data") or {}
        elif event_type == "error":
            last_error = event.get("msg") or "后端执行错误"

        # SSE v2 protocol:
        # {"kind": "terminal", "data": {"status": ..., "result": ...}}
        if event.get("kind") == "terminal":
            terminal = event.get("data") or {}
            if not isinstance(terminal, dict):
                last_error = "SSE terminal 事件格式错误"
                continue
            if terminal.get("status") == "completed":
                result = terminal.get("result")
                last_done = result if isinstance(result, dict) else {}
                last_error = None
            else:
                last_error = terminal.get("message") or "后端执行错误"

    if last_done is not None:
        return last_done
    if last_error:
        return {"error": last_error}
    return {"error": "未收到 SSE terminal/done 事件"}


def ask_database(
    session,
    base_url: str,
    headers: dict[str, str],
    question: str,
    *,
    db_id: str = "",
    llm_id: str = "",
    force_refresh: bool = True,
    timeout: int = 300,
) -> tuple[dict[str, Any], float]:
    """Call /api/ask and return (result_payload, elapsed_seconds)."""
    import time

    payload = {
        "query": question,
        "history": [],
        "force_refresh": force_refresh,
    }
    if db_id:
        payload["db_id"] = db_id
    if llm_id:
        payload["llm_id"] = llm_id

    start = time.time()
    response = session.post(
        f"{base_url}/api/ask",
        json=payload,
        headers=headers,
        stream=True,
        timeout=timeout,
    )
    if response.status_code != 200:
        detail = response.text
        try:
            detail = response.json().get("detail", detail)
        except Exception:
            pass
        return {"error": f"HTTP {response.status_code}: {detail}"}, time.time() - start

    # Network chunks do not necessarily align with UTF-8 character or SSE
    # event boundaries. Use one incremental decoder for the whole response.
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    chunks: list[str] = []
    for chunk in response.iter_content(chunk_size=None):
        if chunk:
            chunks.append(decoder.decode(chunk))
    chunks.append(decoder.decode(b"", final=True))
    elapsed = time.time() - start
    return parse_sse_ask_response("".join(chunks)), elapsed


def extract_sql_statements(sql: str) -> list[str]:
    """Split gold SQL into executable statements (skip line comments)."""
    lines: list[str] = []
    for line in sql.splitlines():
        if line.strip().startswith("--"):
            continue
        lines.append(line)
    cleaned = "\n".join(lines).strip()
    if not cleaned:
        return []

    parts = [part.strip() for part in re.split(r";\s*", cleaned) if part.strip()]
    return [part for part in parts if re.match(r"^(SELECT|WITH)\b", part, re.IGNORECASE)]


def sql_for_ground_truth_execution(sql: str) -> tuple[str, str | None]:
    """
    Pick one executable statement for /api/run_sql (legacy single-statement path).

    Prefer run_all_ground_truth_sql for end-to-end evaluation.
    """
    statements = extract_sql_statements(sql)
    if not statements:
        return sql.strip(), None
    if len(statements) == 1:
        return statements[0], None
    return statements[-1], f"多SQL({len(statements)}条)"


def run_all_ground_truth_sql(
    session,
    base_url: str,
    headers: dict[str, str],
    sql: str,
    *,
    timeout: int = 120,
) -> tuple[list[dict[str, Any]], str | None]:
    """
    Execute every SELECT in gold SQL (supports multi-sub-question benchmarks).

    Returns list of {sql, data, error} and optional batch-level note.
    """
    statements = extract_sql_statements(sql)
    if not statements:
        rows, err = run_ground_truth_sql(session, base_url, headers, sql.strip(), timeout=timeout)
        return [{"sql": sql.strip(), "data": rows, "error": err}], None

    results: list[dict[str, Any]] = []
    for statement in statements:
        rows, err = run_ground_truth_sql(
            session, base_url, headers, statement, timeout=timeout
        )
        results.append({"sql": statement, "data": rows, "error": err})

    note = f"多SQL({len(statements)}条)，已全部执行" if len(statements) > 1 else None
    return results, note


def exact_match_against_gold_bundle(
    gold_bundle: list[dict[str, Any]],
    ask_data: dict[str, Any],
) -> bool:
    """Exact row match: every successful gold result must be covered by AI."""
    gold_datasets = [
        item["data"]
        for item in gold_bundle
        if not item.get("error") and item.get("data") is not None
    ]
    if not gold_datasets:
        return False

    flattened = flatten_ask_result(ask_data)
    ai_datasets: list[list[dict[str, Any]]] = flattened.get("_ai_datasets") or []
    if not ai_datasets and "data" in flattened and flattened.get("data") is not None:
        ai_datasets = [flattened["data"]]
    if not ai_datasets:
        return False

    gold_counter = Counter(_result_set_key(rows) for rows in gold_datasets)
    ai_counter = Counter(_result_set_key(rows) for rows in ai_datasets)
    return all(ai_counter[key] >= count for key, count in gold_counter.items())


def flatten_ask_result(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize simple and complex (/api/ask) payloads for evaluation."""
    if data.get("error"):
        return data

    mode = data.get("mode") or "simple"
    sub_results = data.get("sub_results") or []

    if mode == "complex" and sub_results:
        sql_parts: list[str] = []
        datasets: list[list[dict[str, Any]]] = []
        merged_rows: list[dict[str, Any]] = []
        sub_errors: list[str] = []

        for index, sub in enumerate(sub_results, start=1):
            if not isinstance(sub, dict):
                continue
            title = sub.get("title") or sub.get("query") or f"子查询{index}"
            sub_sql = (sub.get("sql") or "").strip()
            if sub_sql:
                sql_parts.append(f"-- [{title}]\n{sub_sql}")
            if sub.get("error"):
                sub_errors.append(f"{title}: {sub['error']}")
            rows = sub.get("data")
            if rows is not None and not sub.get("error"):
                datasets.append(rows)
                merged_rows.extend(rows)

        flattened = {
            **data,
            "mode": mode,
            "sql": "\n\n".join(sql_parts) if sql_parts else data.get("sql"),
            "data": merged_rows,
            "_ai_datasets": datasets,
            "_sub_errors": sub_errors,
        }
        if sub_errors and not datasets:
            flattened["error"] = "; ".join(sub_errors)
        return flattened

    return {
        **data,
        "mode": mode,
        "_ai_datasets": [data.get("data") or []]
        if data.get("data") is not None and not data.get("error")
        else [],
    }


def compare_ask_with_ground_truth(
    gt_rows: list[dict[str, Any]] | None,
    ask_data: dict[str, Any],
) -> bool:
    """Return True if any AI result set matches ground truth rows."""
    flattened = flatten_ask_result(ask_data)
    datasets: list[list[dict[str, Any]]] = flattened.get("_ai_datasets") or []
    if not datasets:
        rows = flattened.get("data")
        if rows:
            datasets = [rows]
    for candidate in datasets:
        if compare_result_sets(gt_rows, candidate):
            return True
    return False


def ask_result_status(
    ask_data: dict[str, Any],
    *,
    gt_err: str | None,
) -> str:
    """Classify evaluation outcome."""
    if gt_err:
        return classify_ground_truth_error(gt_err)

    flattened = flatten_ask_result(ask_data)
    if flattened.get("error"):
        return "AI失败"

    message = flattened.get("message") or ""
    if "安全拦截" in message and not flattened.get("data") and not flattened.get("_ai_datasets"):
        return "AI失败"

    datasets = flattened.get("_ai_datasets") or []
    has_data = bool(flattened.get("data")) or any(datasets)
    if not has_data and flattened.get("mode") == "complex":
        # 子查询存在报错时才视为失败；纯空结果（数据库本身无记录）应走正常评测路径
        if flattened.get("_sub_errors"):
            return "AI失败(复杂模式无数据)"

    if not has_data and not (flattened.get("sql") or "").strip():
        return "AI无SQL输出"

    return "ok"


def classify_ground_truth_error(error_text: str | None) -> str:
    """Classify benchmark SQL failures separately from AI failures."""
    if not error_text:
        return "ok"
    if is_schema_missing_error(error_text):
        return "基准SQL缺表"
    return "基准SQL失败"


def is_schema_missing_error(error_text: str | None) -> bool:
    """Return True when gold SQL references tables absent from the current DB."""
    if not error_text:
        return False
    text = str(error_text)
    return bool(
        re.search(r"\b1146\b", text)
        or re.search(r"Table ['\"].+['\"] doesn't exist", text, re.IGNORECASE)
        or re.search(r"no such table", text, re.IGNORECASE)
        or re.search(r"does not exist", text, re.IGNORECASE)
    )


def run_ground_truth_sql(
    session,
    base_url: str,
    headers: dict[str, str],
    sql: str,
    *,
    timeout: int = 120,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Execute gold SQL via /api/run_sql."""
    response = session.post(
        f"{base_url}/api/run_sql",
        json={"sql": sql},
        headers=headers,
        timeout=timeout,
    )
    if response.status_code != 200:
        detail = response.text
        try:
            detail = response.json().get("detail", detail)
        except Exception:
            pass
        return None, f"HTTP {response.status_code}: {detail}"

    payload = response.json()
    if payload.get("message") and not payload.get("data") and "安全拦截" in payload.get("message", ""):
        return None, payload["message"]

    return payload.get("data", []), None


def normalize_result_rows(rows: list[dict[str, Any]] | None) -> list[tuple[tuple[str, str], ...]]:
    if not rows:
        return []

    normalized: list[tuple[tuple[str, str], ...]] = []
    for row in rows:
        items = []
        for key, value in row.items():
            items.append((str(key), _normalize_cell(value)))
        normalized.append(tuple(sorted(items)))
    return sorted(normalized)


def _normalize_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value).strip()


def compare_result_sets(
    expected: list[dict[str, Any]] | None,
    actual: list[dict[str, Any]] | None,
) -> bool:
    return normalize_result_rows(expected) == normalize_result_rows(actual)


def _result_set_key(rows: list[dict[str, Any]] | None) -> tuple[tuple[tuple[str, str], ...], ...]:
    return tuple(normalize_result_rows(rows))


def format_data_for_excel(data: Any, is_error: bool = False) -> str:
    if is_error:
        return f"❌ 报错/异常:\n{data}"
    if data is None:
        return "⚠️ 未返回数据"
    if data == []:
        return "[] (空数据)"
    try:
        res_str = json.dumps(data, ensure_ascii=False, indent=2)
        if len(res_str) > 30000:
            return res_str[:30000] + "\n\n...[数据过长已截断]..."
        return res_str
    except Exception as exc:
        return f"❌ 序列化失败: {exc}"
