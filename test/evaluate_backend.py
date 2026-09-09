#!/usr/bin/env python3
"""Batch evaluation for TEXT2SQL backend (/api/ask + /api/run_sql)."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests
from tqdm import tqdm

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from test_utils import (
    ask_database,
    ask_result_status,
    bind_sql_params,
    classify_ground_truth_error,
    exact_match_against_gold_bundle,
    flatten_ask_result,
    format_data_for_excel,
    normalize_customer_id,
    run_all_ground_truth_sql,
)
from llm_judge import (
    LlmJudge,
    build_ai_result_bundle,
    build_gold_result_bundle,
    e2e_pass,
)

# ================= 配置区域 =================
BASE_URL = os.getenv("EVAL_BASE_URL", "http://127.0.0.1:8080")
TEST_CASES_PATH = ROOT / "evaluation_test_cases.json"
TRAIN_CASES_PATH = ROOT / "evaluation_train_cases.json"
PARAMETRIC_CASES_PATH = ROOT / "evaluation_parametric_cases.json"
TEST_PARAMS_PATH = ROOT / "test_params.json"
OUTPUT_EXCEL = ROOT / "evaluation_report.xlsx"

DB_ID = os.getenv("EVAL_DB_ID", "clickhouse: BI_2285")
LLM_ID = os.getenv("EVAL_LLM_ID", "")
TENANT_ID = os.getenv("EVAL_TENANT_ID", "868")
CUSTOMER_ID = normalize_customer_id(os.getenv("EVAL_CUSTOMER_ID", TENANT_ID))

EVAL_USERNAME = os.getenv("EVAL_USERNAME", "admin868")
EVAL_PASSWORD = os.getenv("EVAL_PASSWORD", "admin868")


def build_auth_headers(session: requests.Session) -> dict[str, str]:
    token = os.getenv("EVAL_AUTH_TOKEN", "Bearer REDACTED_CREDENTIAL").strip()
    if token and not token.lower().startswith("bearer "):
        token = f"Bearer {token}"

    if not token and EVAL_PASSWORD:
        response = session.post(
            f"{BASE_URL}/api/login",
            json={
                "tenant_id": TENANT_ID,
                "username": EVAL_USERNAME,
                "password": EVAL_PASSWORD,
            },
            timeout=30,
        )
        if response.status_code != 200:
            raise RuntimeError(f"登录失败 HTTP {response.status_code}: {response.text}")
        token = f"Bearer {response.json()['access_token']}"
        print("✅ 已通过 EVAL_USERNAME / EVAL_PASSWORD 自动登录")

    if not token:
        raise RuntimeError(
            "未配置认证：请设置环境变量 EVAL_AUTH_TOKEN，或设置 EVAL_PASSWORD 以自动登录"
        )

    return {"Authorization": token}


# ============================================


def load_json(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError(f"{path} 必须是 JSON 数组")
    return data


def load_test_params() -> dict:
    if not TEST_PARAMS_PATH.exists():
        return {}
    with TEST_PARAMS_PATH.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


def apply_case_params(case: dict, params_map: dict) -> dict | None:
    case_id = case.get("id")
    overrides = params_map.get(case_id, {})
    extra_params = overrides.get("extra_params")

    if case.get("status") == "parametric" and not extra_params:
        return None

    question = overrides.get("question_override") or case.get("question")
    bound_sql = bind_sql_params(case.get("sql", ""), CUSTOMER_ID, extra_params)
    return {
        **case,
        "question": question,
        "sql": bound_sql,
    }


def prepare_cases(cases: list[dict], params_map: dict) -> list[dict]:
    prepared: list[dict] = []
    for case in cases:
        resolved = apply_case_params(case, params_map)
        if resolved is not None:
            prepared.append(resolved)
    return prepared


def clear_sql_knowledge_base(session: requests.Session, headers: dict[str, str]) -> None:
    print("🧹 正在清空数据库中的 SQL 经验库...")
    try:
        response = session.get(f"{BASE_URL}/api/training", headers=headers, timeout=30)
        if response.status_code != 200:
            print(f"清理经验库失败: HTTP {response.status_code}")
            return

        sql_items = [
            item for item in response.json() if item.get("training_data_type") == "sql"
        ]
        for item in tqdm(sql_items, desc="清理历史数据"):
            session.delete(
                f"{BASE_URL}/api/training/{item['id']}",
                headers=headers,
                timeout=30,
            )
    except Exception as exc:
        print(f"清理经验库失败: {exc}")


def inject_sql_knowledge(session: requests.Session, headers: dict[str, str], pairs: list[dict]) -> None:
    print(f"💉 正在向经验库注入 {len(pairs)} 条数据...")
    for pair in tqdm(pairs, desc="注入数据"):
        payload = {"question": pair["question"], "sql": pair["sql"]}
        session.post(
            f"{BASE_URL}/api/training",
            json=payload,
            headers=headers,
            timeout=30,
        )
    time.sleep(2)


def _format_gold_bundle_for_report(gold_bundle: list[dict]) -> str:
    parts: list[str] = []
    for index, item in enumerate(gold_bundle, start=1):
        if item.get("error"):
            parts.append(f"[SQL-{index}] 错误: {item['error']}")
            continue
        parts.append(
            f"[SQL-{index}] {len(item.get('data') or [])} 行\n"
            + format_data_for_excel(item.get("data"))
        )
    return "\n\n".join(parts) if parts else "无基准结果"


def _judge_summary(judge: dict | None) -> str:
    if not judge:
        return "未评测"
    return (
        f"{LlmJudge.verdict_label(judge.get('verdict', ''))}"
        f"({judge.get('score', 0)}分): {judge.get('reason', '')}"
    )


def _truncate_report_text(text: str, max_chars: int = 30000) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n...[已截断，原始长度 {len(text)} 字符]..."


def _extract_sql_tables(sql: str) -> set[str]:
    tables: set[str] = set()
    if not sql:
        return tables
    for match in re.finditer(
        r"\b(?:FROM|JOIN)\s+([`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?(?:\.[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?)?)",
        sql,
        flags=re.IGNORECASE,
    ):
        name = match.group(1).strip("`\"[]")
        if "." in name:
            name = name.split(".")[-1].strip("`\"[]")
        if name:
            tables.add(name.lower())
    return tables


def _extract_prompt_ddl_table_ranking(prompt: str) -> list[str]:
    tables: list[str] = []
    seen: set[str] = set()
    if not prompt:
        return tables
    for match in re.finditer(
        r"\bCREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"([`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?(?:\.[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?)?)",
        prompt,
        flags=re.IGNORECASE,
    ):
        name = match.group(1).strip("`\"[]")
        if "." in name:
            name = name.split(".")[-1].strip("`\"[]")
        if name:
            normalized = name.lower()
            if normalized not in seen:
                seen.add(normalized)
                tables.append(normalized)
    return tables


def _extract_prompt_ddl_tables(prompt: str) -> set[str]:
    return set(_extract_prompt_ddl_table_ranking(prompt))


def _collect_prompt_records(raw_data: dict) -> list[dict]:
    records: list[dict] = []
    main_prompt = raw_data.get("sql_generation_prompt")
    if main_prompt:
        records.append(
            {
                "scope": "main",
                "title": raw_data.get("title") or "main",
                "query": raw_data.get("query") or "",
                "prompt": main_prompt,
                "matched_rules": raw_data.get("matched_rules") or [],
            }
        )

    for index, sub in enumerate(raw_data.get("sub_results") or [], start=1):
        if not isinstance(sub, dict):
            continue
        prompt = sub.get("sql_generation_prompt")
        if not prompt:
            continue
        records.append(
            {
                "scope": f"sub-{index}",
                "title": sub.get("title") or sub.get("query") or f"子任务{index}",
                "query": sub.get("query") or "",
                "prompt": prompt,
                "matched_rules": sub.get("matched_rules") or [],
            }
        )
    return records


def _format_prompt_records(records: list[dict]) -> str:
    if not records:
        return "未返回 SQL 生成 Prompt"

    parts: list[str] = []
    for item in records:
        prompt = item.get("prompt") or ""
        rules = item.get("matched_rules") or []
        tables = sorted(_extract_prompt_ddl_tables(prompt))
        parts.append(
            f"## {item.get('scope')} | {item.get('title')}\n"
            f"query: {item.get('query') or ''}\n"
            f"prompt_chars: {len(prompt)}\n"
            f"ddl_tables: {', '.join(tables) if tables else '未识别'}\n"
            f"matched_rules_count: {len(rules)}\n"
            f"matched_rules_preview: {_truncate_report_text(json.dumps(rules[:3], ensure_ascii=False, default=str), 3000)}\n"
            f"prompt:\n{prompt}"
        )
    return _truncate_report_text("\n\n".join(parts))


def _format_query_trace(raw_data: dict) -> str:
    trace = raw_data.get("query_trace") or []
    if not trace:
        return "未返回 query_trace"
    return _truncate_report_text(json.dumps(trace, ensure_ascii=False, indent=2, default=str))


def _build_prompt_diagnostics(
    *,
    standard_sql: str,
    generated_sql: str,
    raw_data: dict,
    prompt_records: list[dict],
) -> str:
    return json.dumps(
        _build_prompt_diagnostics_payload(
            standard_sql=standard_sql,
            generated_sql=generated_sql,
            raw_data=raw_data,
            prompt_records=prompt_records,
        ),
        ensure_ascii=False,
        indent=2,
    )


def _build_prompt_diagnostics_payload(
    *,
    standard_sql: str,
    generated_sql: str,
    raw_data: dict,
    prompt_records: list[dict],
) -> dict:
    standard_tables = _extract_sql_tables(standard_sql)
    ai_tables = _extract_sql_tables(generated_sql)
    prompt_tables: set[str] = set()
    prompt_table_rankings: list[list[str]] = []
    matched_rules_count = 0
    for record in prompt_records:
        ranking = _extract_prompt_ddl_table_ranking(record.get("prompt") or "")
        prompt_table_rankings.append(ranking)
        prompt_tables.update(ranking)
        matched_rules_count += len(record.get("matched_rules") or [])

    missing_standard_tables = sorted(standard_tables - prompt_tables)
    ai_tables_not_in_prompt = sorted(ai_tables - prompt_tables)
    ai_tables_not_in_gold = sorted(ai_tables - standard_tables)
    gold_tables_not_in_ai = sorted(standard_tables - ai_tables)
    trace_ranking = []
    for event in raw_data.get("query_trace") or []:
        if event.get("stage") != "ddl_retrieved":
            continue
        values = (event.get("detail") or {}).get("tables") or []
        if values:
            trace_ranking = list(dict.fromkeys(str(value).lower() for value in values if value))
            break

    return {
        "mode": raw_data.get("mode") or "simple",
        "prompt_count": len(prompt_records),
        "matched_rules_count": matched_rules_count,
        "standard_tables": sorted(standard_tables),
        "ai_tables": sorted(ai_tables),
        "prompt_ddl_tables": sorted(prompt_tables),
        # A single SQL-generation prompt has a meaningful DDL order. Complex
        # mode merges multiple independently retrieved prompts, so no global
        # Top-K order is claimed there.
        "prompt_ddl_tables_ranked": trace_ranking,
        "retrieval_ranking_source": "query_trace.ddl_retrieved" if trace_ranking else "",
        "missing_standard_tables_in_prompt": missing_standard_tables,
        "ai_tables_not_in_prompt": ai_tables_not_in_prompt,
        "ai_tables_not_in_standard_sql": ai_tables_not_in_gold,
        "standard_tables_not_in_ai_sql": gold_tables_not_in_ai,
    }


def _has_rag_coverage_gap(diagnostics: dict) -> bool:
    return bool(diagnostics.get("missing_standard_tables_in_prompt"))


def _all_gold_results_empty(gold_bundle: list[dict]) -> bool:
    success_items = [item for item in gold_bundle if not item.get("error")]
    return bool(success_items) and all((item.get("data") or []) == [] for item in success_items)


def _all_ai_results_empty(raw_data: dict) -> bool:
    flattened = flatten_ask_result(raw_data)
    datasets = flattened.get("_ai_datasets") or []
    if not datasets and flattened.get("data") is not None:
        datasets = [flattened.get("data") or []]
    return bool(datasets) and all((rows or []) == [] for rows in datasets)


def _cluster_reasons_for_result(item: dict) -> list[str]:
    reasons: list[str] = []
    status = item.get("端到端结论", "")
    diagnostics = item.get("_prompt_diagnostics_payload") or {}
    sql_eval = str(item.get("SQL-LLM评估") or "")
    result_eval = str(item.get("结果-LLM评估") or "")
    ai_sql = str(item.get("AI 生成 SQL") or "")
    ai_result = str(item.get("AI 查询结果") or "")

    if status in {"基准SQL缺表", "基准SQL失败", "基准SQL部分失败"}:
        reasons.append(status)
    if status in {"AI失败", "AI失败(复杂模式无数据)", "AI反问", "AI无SQL输出"}:
        reasons.append(status)
    if diagnostics.get("missing_standard_tables_in_prompt"):
        reasons.append("RAG召回缺表")
    if diagnostics.get("ai_tables_not_in_prompt"):
        reasons.append("AI使用Prompt外表")
    if diagnostics.get("ai_tables_not_in_standard_sql"):
        reasons.append("AI疑似用错表")
    if diagnostics.get("standard_tables_not_in_ai_sql"):
        reasons.append("AI漏用标准表")
    if "硬编码" in sql_eval or re.search(r"'20\d{2}-\d{2}-\d{2}", ai_sql):
        reasons.append("时间硬编码")
    if re.search(r"缺少|缺失|漏掉|未包含|信息不完整", sql_eval + result_eval):
        reasons.append("输出字段/指标缺失")
    # 仅当评估文本明确说明把门店指标统计成了会员指标时才标记，避免"查各门店会员数"被误判
    if re.search(r"门店数|门店", str(item.get("提问") or "")) and re.search(
        r"把.*?会员|应统计门店.*?统计成会员|统计对象.*?混淆|门店数.*?变成.*?会员|与门店无关.*?会员",
        sql_eval + result_eval,
    ):
        reasons.append("统计对象混淆")
    if "CLARIFY:" in ai_result or "触发 AI 拦截与反问" in ai_result:
        reasons.append("AI反问")
    if not reasons and status != "通过":
        reasons.append("其他未通过")
    return reasons


def evaluate_case(
    session: requests.Session,
    headers: dict[str, str],
    case: dict,
    stage_name: str,
    *,
    judge: LlmJudge | None = None,
    skip_llm_judge: bool = False,
) -> dict:
    case_id = case.get("id", "")
    question = case.get("question", "")
    standard_sql = case.get("sql", "")
    bound_sql = bind_sql_params(standard_sql, CUSTOMER_ID)

    gold_exec_bundle, gt_note = run_all_ground_truth_sql(
        session, BASE_URL, headers, bound_sql
    )
    gt_errors = [item["error"] for item in gold_exec_bundle if item.get("error")]
    gt_success = [item for item in gold_exec_bundle if not item.get("error")]
    gt_batch_err = "; ".join(str(error) for error in gt_errors) if gt_errors else None
    gt_error_status = classify_ground_truth_error(gt_batch_err)
    if gt_errors and gt_success:
        gt_error_status = "基准SQL部分失败"
    final_gt_str = (
        format_data_for_excel(gt_batch_err, is_error=True)
        if gt_batch_err and not gt_success
        else _format_gold_bundle_for_report(gold_exec_bundle)
    )

    generated_sql = ""
    final_ai_str = ""
    exp_str = ""
    rules_str = ""
    note = gt_note or ""
    elapsed = 0.0
    exact_match = ""
    sql_judge_result: dict | None = None
    result_judge_result: dict | None = None
    e2e_verdict = ""
    raw_data: dict = {}
    ai_mode = ""
    prompt_records: list[dict] = []
    prompt_records_str = ""
    prompt_diagnostics = ""
    prompt_diagnostics_payload: dict = {}
    query_trace_str = ""

    try:
        raw_data, elapsed = ask_database(
            session,
            BASE_URL,
            headers,
            question,
            db_id=DB_ID,
            llm_id=LLM_ID,
            force_refresh=True,
        )
        data = flatten_ask_result(raw_data)
        ai_mode = raw_data.get("mode") or data.get("mode") or "simple"

        generated_sql = (data.get("sql") or "").strip() or "无 SQL 输出"
        prompt_records = _collect_prompt_records(raw_data)
        prompt_records_str = _format_prompt_records(prompt_records)
        prompt_diagnostics_payload = _build_prompt_diagnostics_payload(
            standard_sql=standard_sql,
            generated_sql=generated_sql if generated_sql != "无 SQL 输出" else "",
            raw_data=raw_data,
            prompt_records=prompt_records,
        )
        prompt_diagnostics = json.dumps(prompt_diagnostics_payload, ensure_ascii=False, indent=2)
        query_trace_str = _format_query_trace(raw_data)
        if ai_mode == "complex":
            note = (note + "; " if note else "") + f"AI复杂模式({len(raw_data.get('sub_results') or [])}个子查询)"

        if data.get("error"):
            final_ai_str = format_data_for_excel(data["error"], is_error=True)
        elif data.get("message") and not data.get("data") and "安全拦截" in data.get("message", ""):
            final_ai_str = format_data_for_excel(data["message"], is_error=True)
        else:
            final_ai_str = format_data_for_excel(build_ai_result_bundle(raw_data))

        status = ask_result_status(data, gt_err=gt_batch_err)
        if gt_error_status != "ok":
            e2e_verdict = gt_error_status
        elif status != "ok":
            is_clarification = bool(
                raw_data.get("clarification_required")
                or (raw_data.get("context_resolution") or {}).get("action") == "clarify"
                or "CLARIFY:" in final_ai_str
                or "触发 AI 拦截与反问" in final_ai_str
            )
            if is_clarification:
                e2e_verdict = "AI反问"
            else:
                e2e_verdict = status
        elif generated_sql == "无 SQL 输出":
            # A successful result without SQL usually means the evaluation
            # account lacks view_sql permission. Do not send an empty query to
            # the SQL judge as though that were the model's actual output.
            e2e_verdict = "AI无SQL输出"
        elif _has_rag_coverage_gap(prompt_diagnostics_payload):
            e2e_verdict = "RAG召回缺表"
        else:
            if exact_match_against_gold_bundle(gold_exec_bundle, raw_data):
                exact_match = "是"
            else:
                exact_match = "否"

            if not skip_llm_judge and judge is not None:
                gold_for_judge = build_gold_result_bundle(gold_exec_bundle)
                ai_for_judge = build_ai_result_bundle(raw_data)
                sql_judge_result = judge.judge_sql(
                    question=question,
                    gold_sql=bound_sql,
                    ai_sql=generated_sql if generated_sql != "无 SQL 输出" else "",
                    gold_statements=gold_for_judge,
                    ai_mode=ai_mode,
                    note=note,
                )
                result_judge_result = judge.judge_results(
                    question=question,
                    gold_bundle=gold_for_judge,
                    ai_bundle=ai_for_judge,
                    note=note,
                )
                e2e_verdict = (
                    "通过"
                    if e2e_pass(
                        sql_judge_result,
                        result_judge_result,
                        empty_result_pair=(
                            _all_gold_results_empty(gold_exec_bundle)
                            and _all_ai_results_empty(raw_data)
                        ),
                    )
                    else "未通过"
                )
            else:
                e2e_verdict = "通过" if exact_match == "是" else "未通过(仅精确匹配)"

        experiences = raw_data.get("matched_experiences") or []
        exp_str = (
            "".join(
                f"Q: {item.get('question')}\n"
                for item in experiences[:2]
                if isinstance(item, dict)
            )
            if experiences
            else "未召回 SQL"
        )

        rules = raw_data.get("matched_rules") or []
        rules_str = "\n".join(rules[:3]) if rules else "未召回业务规则"

    except Exception as exc:
        final_ai_str = format_data_for_excel(str(exc), is_error=True)
        e2e_verdict = "AI失败"

    return {
        "实验阶段": stage_name,
        "题号": case_id,
        "提问": question,
        "端到端结论": e2e_verdict,
        "结果-精确一致": exact_match or "—",
        "SQL-LLM评估": _judge_summary(sql_judge_result),
        "结果-LLM评估": _judge_summary(result_judge_result),
        "备注": note.strip("; "),
        "标准 SQL": standard_sql,
        "AI 模式": ai_mode,
        "AI 生成 SQL": generated_sql,
        "标准查询结果": final_gt_str,
        "AI 查询结果": final_ai_str,
        "SQL生成Prompt": prompt_records_str,
        "Prompt诊断": prompt_diagnostics,
        "Query Trace": query_trace_str,
        "命中业务规则 (Top 3)": rules_str,
        "召回的经验库 (SQL)": exp_str,
        "耗时(s)": round(elapsed, 2),
        "_prompt_records": prompt_records,
        "_prompt_diagnostics_payload": prompt_diagnostics_payload,
    }


def run_evaluation_batch(
    session: requests.Session,
    headers: dict[str, str],
    test_cases: list[dict],
    stage_name: str,
    *,
    judge: LlmJudge | None = None,
    skip_llm_judge: bool = False,
    workers: int = 1,
) -> list[dict]:
    workers = max(1, workers)
    if workers == 1:
        return [
            evaluate_case(session, headers, case, stage_name, judge=judge, skip_llm_judge=skip_llm_judge)
            for case in tqdm(test_cases, desc=f"评估 [{stage_name}]")
        ]

    thread_local = threading.local()

    def get_worker_session() -> requests.Session:
        worker_session = getattr(thread_local, "session", None)
        if worker_session is None:
            worker_session = requests.Session()
            worker_session.trust_env = False
            thread_local.session = worker_session
        return worker_session

    def get_worker_judge() -> LlmJudge | None:
        if skip_llm_judge or judge is None:
            return None
        worker_judge = getattr(thread_local, "judge", None)
        if worker_judge is None:
            worker_judge = LlmJudge(
                api_key=judge.api_key,
                base_url=judge.base_url,
                model=judge.model,
                temperature=judge.temperature,
            )
            thread_local.judge = worker_judge
        return worker_judge

    def evaluate_case_in_worker(case: dict) -> dict:
        return evaluate_case(
            get_worker_session(),
            headers,
            case,
            stage_name,
            judge=get_worker_judge(),
            skip_llm_judge=skip_llm_judge,
        )

    indexed_results: list[dict | None] = [None] * len(test_cases)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(evaluate_case_in_worker, case): index
            for index, case in enumerate(test_cases)
        }
        for future in tqdm(as_completed(futures), total=len(futures), desc=f"评估 [{stage_name}]"):
            index = futures[future]
            indexed_results[index] = future.result()

    return [item for item in indexed_results if item is not None]


def write_report(all_results: list[dict], output_path: Path) -> None:
    json_path = output_path.with_suffix(".json")
    json_path.write_text(
        json.dumps(all_results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"📄 原始结果 JSON: {json_path}")

    table_results = [
        {key: value for key, value in item.items() if not str(key).startswith("_")}
        for item in all_results
    ]
    df = pd.DataFrame(table_results)
    try:
        df.to_excel(output_path, index=False, sheet_name="详细对比数据", engine="openpyxl")
    except ImportError:
        csv_path = output_path.with_suffix(".csv")
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        print(f"⚠️ 未安装 openpyxl，已改存 CSV: {csv_path}")
    write_failure_clusters(all_results, output_path)


def write_failure_clusters(all_results: list[dict], output_path: Path) -> None:
    cluster_rows: list[dict] = []
    reason_counter: Counter[str] = Counter()

    for item in all_results:
        status = item.get("端到端结论", "")
        if status == "通过":
            continue
        reasons = _cluster_reasons_for_result(item)
        reason_counter.update(reasons)
        cluster_rows.append(
            {
                "题号": item.get("题号", ""),
                "提问": item.get("提问", ""),
                "端到端结论": status,
                "主原因": reasons[0] if reasons else "其他",
                "原因集合": "、".join(reasons),
                "SQL-LLM评估": item.get("SQL-LLM评估", ""),
                "结果-LLM评估": item.get("结果-LLM评估", ""),
                "Prompt诊断": item.get("Prompt诊断", ""),
            }
        )

    cluster_payload = {
        "summary": dict(reason_counter.most_common()),
        "items": cluster_rows,
    }
    json_path = output_path.with_name(f"{output_path.stem}_clusters_ds.json")
    csv_path = output_path.with_name(f"{output_path.stem}_clusters_ds.csv")
    json_path.write_text(
        json.dumps(cluster_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    pd.DataFrame(cluster_rows).to_csv(csv_path, index=False, encoding="utf-8-sig")
    print(f"🧩 失败聚类 JSON: {json_path}")
    print(f"🧩 失败聚类 CSV: {csv_path}")


def summarize_results(results: list[dict]) -> dict[str, int]:
    excluded_statuses = {"基准SQL缺表", "基准SQL失败", "基准SQL部分失败"}
    evaluable = [
        item for item in results if item.get("端到端结论") not in excluded_statuses
    ]
    return {
        "total": len(results),
        "evaluable": len(evaluable),
        "passed": sum(1 for item in evaluable if item.get("端到端结论") == "通过"),
        "exact": sum(1 for item in evaluable if item.get("结果-精确一致") == "是"),
        "schema_missing": sum(1 for item in results if item.get("端到端结论") == "基准SQL缺表"),
        "gold_failed": sum(1 for item in results if item.get("端到端结论") == "基准SQL失败"),
        "gold_partial_failed": sum(
            1 for item in results if item.get("端到端结论") == "基准SQL部分失败"
        ),
        "rag_missing": sum(1 for item in results if item.get("端到端结论") == "RAG召回缺表"),
        "ai_clarify": sum(1 for item in results if item.get("端到端结论") == "AI反问"),
        "ai_no_sql": sum(1 for item in results if item.get("端到端结论") == "AI无SQL输出"),
        "ai_failed": sum(
            1 for item in results
            if str(item.get("端到端结论") or "").startswith("AI失败")
        ),
    }


def run_full_ablation_study(
    session: requests.Session,
    headers: dict[str, str],
    test_cases: list[dict],
    train_cases: list[dict],
    *,
    judge: LlmJudge | None = None,
    skip_llm_judge: bool = False,
) -> None:
    print(f"🚀 启动 RAG 消融评测 | 测试集: {len(test_cases)} 条 | 训练集: {len(train_cases)} 条\n")

    half_idx = max(1, int(len(train_cases) * 0.5))
    train_50 = train_cases[:half_idx]
    train_100 = train_cases[half_idx:]
    seen_test_cases = random.sample(train_cases, min(5, len(train_cases)))

    all_results: list[dict] = []

    print("========== 阶段 1/3: 0% 经验库 ==========")
    clear_sql_knowledge_base(session, headers)
    all_results.extend(
        run_evaluation_batch(
            session, headers, test_cases, "0%_未知题",
            judge=judge, skip_llm_judge=skip_llm_judge,
        )
    )

    print("========== 阶段 2/3: 50% 经验库 ==========")
    inject_sql_knowledge(session, headers, train_50)
    all_results.extend(
        run_evaluation_batch(
            session, headers, test_cases, "50%_未知题",
            judge=judge, skip_llm_judge=skip_llm_judge,
        )
    )

    print("========== 阶段 3/3: 100% 经验库 ==========")
    inject_sql_knowledge(session, headers, train_100)
    all_results.extend(
        run_evaluation_batch(
            session, headers, test_cases, "100%_未知题",
            judge=judge, skip_llm_judge=skip_llm_judge,
        )
    )

    print("========== 附加阶段: 经验库原题抽查 ==========")
    all_results.extend(
        run_evaluation_batch(
            session, headers, seen_test_cases, "100%_已知题(服从性测试)",
            judge=judge, skip_llm_judge=skip_llm_judge,
        )
    )

    print(f"📊 正在生成最终数据报告: {OUTPUT_EXCEL}")
    write_report(all_results, OUTPUT_EXCEL)
    print("🎉 跑批完成！")


def run_quick_evaluation(
    session: requests.Session,
    headers: dict[str, str],
    test_cases: list[dict],
    *,
    judge: LlmJudge | None = None,
    skip_llm_judge: bool = False,
    workers: int = 1,
) -> None:
    mode_label = "端到端评测(LLM+精确)" if judge and not skip_llm_judge else "端到端评测(仅精确)"
    print(f"🚀 启动{mode_label} | 测试集: {len(test_cases)} 条 | 并发: {workers}\n")
    results = run_evaluation_batch(
        session,
        headers,
        test_cases,
        "quick",
        judge=judge,
        skip_llm_judge=skip_llm_judge,
        workers=workers,
    )
    quick_report = ROOT / "evaluation_report_quick_ds.xlsx"
    write_report(results, quick_report)

    summary = summarize_results(results)
    print(f"📊 报告: {quick_report}")
    print(
        "✅ 可评测端到端通过: "
        f"{summary['passed']}/{summary['evaluable']} | "
        f"精确一致: {summary['exact']}/{summary['evaluable']}"
    )
    print(
        "🧾 基准不可评测: "
        f"缺表 {summary['schema_missing']} | "
        f"基准失败 {summary['gold_failed']} | "
        f"部分失败 {summary['gold_partial_failed']} | "
        f"总样例 {summary['total']}"
    )
    print(
        "🔎 根因诊断: "
        f"RAG召回缺表 {summary['rag_missing']} | "
        f"AI反问 {summary['ai_clarify']} | "
        f"AI无SQL输出 {summary['ai_no_sql']} | "
        f"AI执行失败 {summary['ai_failed']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate TEXT2SQL backend against extracted cases.")
    parser.add_argument(
        "--mode",
        choices=("quick", "ablation"),
        default="quick",
        help="quick=单次评测; ablation=RAG 消融实验",
    )
    parser.add_argument(
        "--include-parametric",
        action="store_true",
        help="合并 parametric 用例（需 test_params.json 提供参数）",
    )
    parser.add_argument(
        "--extract",
        action="store_true",
        help="运行前先执行 extract_test_cases.py",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=90,
        help="仅评测前 N 条（0 表示全部）",
    )
    parser.add_argument(
        "--skip-llm-judge",
        action="store_true",
        help="跳过 LLM 语义评判，仅做精确结果匹配",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=int(os.getenv("EVAL_WORKERS", "1")),
        help="quick 模式并发评测线程数（ablation 模式仍串行）",
    )
    args = parser.parse_args()

    if args.extract:
        from extract_test_cases import extract_cases, write_outputs

        cases = extract_cases(ROOT / "question_answer_for_test.md")
        write_outputs(cases, ROOT)

    if not TEST_CASES_PATH.exists():
        print("❌ 未找到 evaluation_test_cases.json，请先运行: python extract_test_cases.py")
        return

    test_cases = load_json(TEST_CASES_PATH)
    train_cases = load_json(TRAIN_CASES_PATH) if TRAIN_CASES_PATH.exists() else []
    params_map = load_test_params()

    if args.include_parametric and PARAMETRIC_CASES_PATH.exists():
        parametric_cases = load_json(PARAMETRIC_CASES_PATH)
        test_cases = test_cases + parametric_cases

    test_cases = prepare_cases(test_cases, params_map)
    train_cases = prepare_cases(train_cases, params_map)

    if args.limit > 0:
        test_cases = test_cases[: args.limit]
        train_cases = train_cases[: args.limit]

    if not test_cases:
        print("❌ 没有可执行的测试用例。若包含 parametric 题，请先配置 test/test_params.json")
        return

    with requests.Session() as session:
        session.trust_env = False
        try:
            headers = build_auth_headers(session)
        except RuntimeError as exc:
            print(f"❌ {exc}")
            return

        judge: LlmJudge | None = None
        if not args.skip_llm_judge:
            try:
                judge = LlmJudge()
                print(f"🤖 LLM Judge: {judge.model} @ {judge.base_url}\n")
            except ValueError as exc:
                print(f"⚠️ {exc}，将仅使用精确匹配\n")

        if args.mode == "ablation":
            if args.workers > 1:
                print("ℹ️ ablation 模式会修改经验库状态，已保持串行评测")
            if not train_cases:
                print("❌ ablation 模式需要 evaluation_train_cases.json")
                return
            run_full_ablation_study(
                session,
                headers,
                test_cases,
                train_cases,
                judge=judge,
                skip_llm_judge=args.skip_llm_judge,
            )
        else:
            run_quick_evaluation(
                session,
                headers,
                test_cases,
                judge=judge,
                skip_llm_judge=args.skip_llm_judge,
                workers=args.workers,
            )


if __name__ == "__main__":
    main()
