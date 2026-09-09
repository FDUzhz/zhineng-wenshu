"""通用问答工作流。

负责请求级编排、上下文/RAG 准备、回答引擎选择、SSE 事件与结果持久化。
SQL 生成本身由 services.sql_generation 承担；将来可在此接入非 SQL 的表数据分析引擎。
"""

import asyncio
from collections import OrderedDict
import datetime
import hashlib
import json
import os
import re
import time
import uuid
from threading import Lock

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from openai import OpenAI
from sqlalchemy.orm import Session

from core.config import get_effective_tenant_settings, get_platform_settings
from core.db import SessionLocal
from core.logging import get_logger
from core.models import AnalysisTemplateVersion, Tenant
from core.state import app_state
from core.tenant_isolation import resolve_tenant_customer_id
from repositories.analysis import get_owned_run
from services.analysis.adaptive_loop import build_full_count_query, execute_derived_followup, plan_followup
from services.analysis.lease import release_run_lease, renew_run_lease, try_acquire_run_lease
from services.analysis.legacy_bridge import (
    complete_run,
    is_run_interrupted,
    mark_run_status,
    mark_source_preview,
    persist_adaptive_step,
    persist_pipeline_event,
    reconcile_sources,
    record_artifact,
    record_sources,
)
from services.analysis.source_discovery import discover_sources_from_ddl
from services.analysis.source_preview import (
    build_source_preview_describe_sql,
    build_source_preview_metadata_sql,
    build_source_preview_spec_from_columns,
    label_source_preview_rows,
    mask_source_preview_rows,
    source_preview_column_labels,
)
from services.analysis.source_selection import (
    actual_sources_for_sql,
    enrich_source_candidates,
    select_relevant_sources,
    select_relevant_sources_fast,
)
from services.business_kb_migration import get_migrated_source_ids, mark_source_migrated
from services.context_gate import (
    compact_history_for_context_gate,
    get_latest_successful_sql_context,
    resolve_conversational_query,
)
from services.query_context import QueryContext, QueryTrace, RetrievedContext
from services.rag_retriever import (
    _filter_rule_docs_by_scope,
    _load_ddl_docs_from_training_data,
    _load_keyword_docs_from_training_data,
    build_ddl_log_payload,
    build_matched_rules_prompt,
    build_rule_log_payload,
    build_similar_sql_hint,
    collect_tables_from_sql_examples,
    estimate_ddl_retrieval_quality,
    estimate_retrieval_confidence,
    estimate_rule_retrieval_quality,
    estimate_similar_sql_quality,
    extract_ranked_table_names_from_ddl,
    extract_table_names_from_ddl,
    filter_sql_items_by_applicability,
    filter_similar_sql_items,
    hybrid_retrieve_ddl,
    hybrid_retrieve_rule_docs,
    merge_sql_search_items,
    rerank_sql_items,
    retrieve_related_ddl_multi_intent,
    retrieve_similar_question_sql,
    schema_fingerprint,
)
from services.sql_execution import ExecutionCancelledError, execute_sql_with_timeout
from services.streaming import normalize_legacy_event
from services.sql_generation import (
    ENABLE_RULE_STRICT_TABLE_CHECK,
    SQL_GENERATION_SYSTEM_PROMPT,
    SQL_EXECUTOR,
    _elapsed_ms,
    _filter_ddl_to_tables,
    add_token_usage,
    build_business_logic_plan,
    build_empty_result_presentation,
    build_evidence_summary,
    build_result_verification,
    dataframe_to_json_records,
    extract_llm_token_usage,
    extract_rule_referenced_tables,
    extract_rule_table_constraints,
    extract_sql_table_names,
    extract_tables_with_column_from_ddl,
    get_token_count,
    merge_token_usage,
    new_token_usage,
    SqlGenerationEngine,
)

# Shared audit/cache/runtime helpers are intentionally router-independent so
# future answer engines can reuse the same safety and observability boundary.
from services.chat_support import (
    SOURCE_PREVIEW_EXECUTOR,
    _brief_rule_name,
    _get_source_error_message,
    _join_preview,
    _mask_source_for_trace,
    _resolve_saved_data_source,
    _saved_data_source_candidates,
    build_question_cache_key,
    get_cached_exact_sql,
    get_cached_rag_similar,
    invalidate_question_caches,
    log_qa_record,
    log_sql_failure_sample,
    set_cached_exact_sql,
    set_cached_rag_similar,
)


logger = get_logger(component="chat_workflow")


def _tenant_effective_settings(db: Session, tenant: Tenant | None) -> dict:
    return get_effective_tenant_settings(tenant.settings if tenant else None, get_platform_settings(db))


PREVIEW_SEMANTIC_MIN_CONFIDENCE = 0.7
# A source preview contains at most 20 rows. Keeping every observed value in
# that bounded sample recognises ordinary status/channel enums without an
# unbounded data scan.
PREVIEW_SEMANTIC_MAX_DISTINCT_VALUES = 20
PREVIEW_SEMANTIC_CACHE_SIZE = 256
PREVIEW_SEMANTIC_PROMPT_VERSION = "relaxed-low-cardinality-v3"
_preview_semantic_cache: OrderedDict[str, dict] = OrderedDict()
_preview_semantic_cache_lock = Lock()


def _apply_vn_llm_config(vn_instance, client, model: str, temperature: float) -> None:
    vn_instance.client = client
    vn_instance.model = model
    vn_instance.config['model'] = model
    vn_instance.config['temperature'] = temperature
    vn_instance.temperature = temperature


def _preview_value_key(value) -> str:
    """Return the stable string key used by LLM-produced display mappings."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _preview_distinct_values(rows: list[dict], fields: list[str]) -> dict[str, list[dict]]:
    """Build bounded low-cardinality samples without exposing complete rows."""
    result = {}
    for field in fields:
        counts = {}
        original_values = {}
        overflow = False
        for row in rows or []:
            value = row.get(field)
            if value is None:
                continue
            key = _preview_value_key(value)
            counts[key] = counts.get(key, 0) + 1
            original_values.setdefault(key, value)
            if len(counts) > PREVIEW_SEMANTIC_MAX_DISTINCT_VALUES:
                overflow = True
                break
        if counts and not overflow:
            result[field] = [
                {"value": original_values[key], "count": count}
                for key, count in counts.items()
            ]
    return result


def _extract_preview_semantic_json(content: str) -> dict:
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return {}
    try:
        payload = json.loads(match.group())
        return payload if isinstance(payload, dict) else {}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def _validate_preview_semantics(
    payload: dict,
    columns: list[dict],
    distinct_values: dict[str, list[dict]],
) -> dict[str, dict]:
    """Accept only high-confidence mappings grounded in observed source values."""
    columns_by_field = {
        str(column.get("field") or ""): column
        for column in columns
        if column.get("field")
    }
    allowed_fields = set(columns_by_field)
    used_labels = set()
    semantics = {}
    for item in payload.get("columns") or []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "")
        if field not in allowed_fields or field not in distinct_values:
            continue
        try:
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        if confidence < PREVIEW_SEMANTIC_MIN_CONFIDENCE or item.get("semantic_type") not in {
            "enum", "categorical", "boolean"
        }:
            continue
        raw_mapping = item.get("value_labels")
        if not isinstance(raw_mapping, dict) or not 1 <= len(raw_mapping) <= PREVIEW_SEMANTIC_MAX_DISTINCT_VALUES:
            continue
        observed = {_preview_value_key(entry.get("value")) for entry in distinct_values[field]}
        value_labels = {
            _preview_value_key(raw): str(label).strip()[:80]
            for raw, label in raw_mapping.items()
            if _preview_value_key(raw) in observed and str(label or "").strip()
        }
        # Preserve raw values that cannot be explained, but still use a useful
        # partial mapping. A rare code in the sample should not hide the whole
        # status field.
        if not observed or not value_labels:
            continue
        display_name = str(item.get("display_name") or "").strip()[:80]
        if (
            not display_name
            or display_name in used_labels
        ):
            continue
        used_labels.add(display_name)
        semantics[field] = {
            "display_name": display_name,
            "semantic_type": "enum",
            "value_labels": value_labels,
            "confidence": confidence,
        }
    return semantics


def _apply_preview_semantics(
    rows: list[dict],
    base_labels: dict[str, str],
    semantics: dict[str, dict],
) -> list[dict]:
    """Apply validated display metadata while leaving database values untouched."""
    labels = dict(base_labels or {})
    used_labels = set(labels.values())
    for field, semantic in semantics.items():
        display_name = semantic.get("display_name")
        old_label = labels.get(field, field)
        if display_name and (display_name == old_label or display_name not in used_labels):
            used_labels.discard(old_label)
            labels[field] = display_name
            used_labels.add(display_name)

    display_rows = []
    for row in rows or []:
        display_row = {}
        for field, value in row.items():
            semantic = semantics.get(field) or {}
            mapped = (semantic.get("value_labels") or {}).get(_preview_value_key(value), value)
            display_row[labels.get(field, field)] = mapped
        display_rows.append(display_row)
    return display_rows


def _infer_preview_semantics(
    client: OpenAI,
    model: str,
    columns: list[dict],
    rows: list[dict],
    cache_scope: str,
) -> tuple[dict[str, dict], object | None, str, str]:
    """Use one lightweight structured call to enrich a table preview."""
    fields = [str(column.get("field") or "") for column in columns if column.get("field")]
    distinct_values = _preview_distinct_values(rows, fields)
    eligible_columns = [
        column for column in columns
        if column.get("field") in distinct_values and str(column.get("comment") or "").strip()
    ]
    if not eligible_columns:
        return {}, None, "", ""
    input_payload = {
        "columns": [
            {
                "field": column.get("field"),
                "data_type": column.get("data_type") or "",
                "comment": column.get("comment") or "",
                "observed_values": distinct_values.get(column.get("field"), []),
            }
            for column in eligible_columns
        ]
    }
    cache_material = json.dumps(
        {
            "scope": cache_scope,
            "model": model,
            "prompt_version": PREVIEW_SEMANTIC_PROMPT_VERSION,
            "input": input_payload,
        },
        ensure_ascii=False, sort_keys=True, default=str,
    )
    cache_key = hashlib.sha256(cache_material.encode("utf-8")).hexdigest()
    with _preview_semantic_cache_lock:
        cached = _preview_semantic_cache.get(cache_key)
        if cached is not None:
            _preview_semantic_cache.move_to_end(cache_key)
            return cached, None, "", ""

    prompt = f"""
你是企业数据探查中的“字段语义解析器”。请从字段元数据和样本中识别低基数字段的业务显示名称及枚举值含义。

字段元数据与低基数样本：
{json.dumps(input_payload, ensure_ascii=False, default=str)}

要求：
1. 处理枚举、布尔值和其他低基数字段；优先依据注释或数据字典，字段名和样本仅可用于补充判断。
2. display_name 使用简短、清晰的中文业务名；不要直接复述 field，也不要附带枚举说明。
3. value_labels 的键必须对应 observed_values 中的真实值；只填写有把握的值，未填写的值将保留原样显示。
4. 不确定时不要输出该字段；不得改变输入中不存在的值。
5. confidence 反映字段和已填写映射的可靠程度；注释明确时应使用较高分数。

只输出 JSON 对象，结构为：
- columns: 枚举字段数组
- columns[].field: 输入中的字段名原文
- columns[].display_name: comment 中的字段标签原文
- columns[].semantic_type: 固定为 enum
- columns[].value_labels: observed_values 到 comment 中枚举含义的完整映射
- columns[].confidence: 0 到 1 的数值
没有可靠枚举时输出 {{"columns":[]}}。
""".strip()
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=900,
    )
    content = str(response.choices[0].message.content or "")
    semantics = _validate_preview_semantics(
        _extract_preview_semantic_json(content), eligible_columns, distinct_values
    )
    with _preview_semantic_cache_lock:
        _preview_semantic_cache[cache_key] = semantics
        _preview_semantic_cache.move_to_end(cache_key)
        while len(_preview_semantic_cache) > PREVIEW_SEMANTIC_CACHE_SIZE:
            _preview_semantic_cache.popitem(last=False)
    return semantics, response, prompt, content


async def run_ask_workflow(request, current_user: dict, db: Session):
    """
    自然语言查询主入口。

    完整的请求处理流程：
    1. 多轮对话上下文重写（LLM Query Rewriting）
    2. RAG 混合检索（向量 + 关键词 + 重排序）
    3. 复杂问题检测 → 委派给 complex_engine 多智能体管线
    4. 缓存检查（精确 SQL 缓存 + RAG 相似问题缓存）
    5. 调用共享 SQL 生成管线
    6. 结果总结与图表建议（LLM 格式化）
    7. 审计日志记录

    通过 SSE (Server-Sent Events) 流式返回进度和最终结果。
    """
    queue = asyncio.Queue()
    pending_source_previews: list[tuple[asyncio.Task, str, str]] = []
    # 来源精选后台任务（与 SQL 生成并行）。emit_done 会先等待它完成，
    # 保证 sources_discovered 事件永远先于 done 到达前端。
    source_selection_task: asyncio.Task | None = None
    loop = asyncio.get_event_loop()
    can_view_sql_payload = False
    can_preview_sources = False
    lease_owner = f"pid-{os.getpid()}:{uuid.uuid4().hex}"
    lease_renew_lock = Lock()
    last_lease_renewal = 0.0

    def renew_execution_lease(force: bool = False):
        nonlocal last_lease_renewal
        if not request.analysis_run_id:
            return
        now = time.monotonic()
        if not force and now - last_lease_renewal < 10:
            return
        with lease_renew_lock:
            now = time.monotonic()
            if not force and now - last_lease_renewal < 10:
                return
            lease_db = SessionLocal()
            try:
                if renew_run_lease(lease_db, request.analysis_run_id, lease_owner):
                    last_lease_renewal = now
            finally:
                lease_db.close()

    def public_result_payload(payload: dict) -> dict:
        """Keep operational internals out of normal-user SSE/history payloads."""
        if can_view_sql_payload:
            return payload
        safe = dict(payload)
        safe.pop("sql", None)
        safe.pop("thought_process", None)
        safe.pop("sql_generation_prompt", None)
        safe.pop("matched_rules", None)
        safe.pop("matched_experiences", None)
        safe.pop("query_trace", None)
        if safe.get("error"):
            safe["error"] = "查询未完成，请调整问题后重试。"
            if safe.get("title") == "SQL任务执行失败":
                safe["message"] = "本次查询未能完成，系统已停止执行以保护数据安全。请调整问题后重试。"
        if isinstance(safe.get("sub_results"), list):
            safe["sub_results"] = [
                {
                    k: v for k, v in item.items()
                    if k not in {"sql", "thought_process", "sql_generation_prompt", "matched_rules", "timings", "error"}
                }
                | ({"error": "该分析步骤未完成。"} if item.get("error") else {})
                for item in safe["sub_results"]
            ]
        return safe

    def emit_threadsafe(stage, msg, detail=None):
        """
        供后台线程调用的线程安全进度推送。

        通过 loop.call_soon_threadsafe 将回调调度到事件循环线程，
        避免跨线程直接操作 asyncio.Queue 的线程安全问题。
        """
        renew_execution_lease()
        loop.call_soon_threadsafe(queue.put_nowait, {"type": "task", "stage": stage, "status": "running", "msg": msg, "detail": detail or {}})

    async def emit_progress(stage, msg):
        """
        供事件循环内调用的异步进度推送。

        立即将进度事件推入队列并让出控制权，
        确保 SSE 消费者能立即收到数据。
        """
        renew_execution_lease()
        queue.put_nowait({"type": "task", "stage": stage, "status": "running", "msg": msg})
        await asyncio.sleep(0)

    async def emit_task(stage, status, msg=None, detail=None):
        """推送结构化任务状态，供前端任务清单展示。"""
        renew_execution_lease()
        queue.put_nowait({
            "type": "task",
            "stage": stage,
            "status": status,
            "msg": msg,
            "detail": detail or {},
        })
        await asyncio.sleep(0)

    async def emit_done(data):
        """推送最终结果事件。"""
        # 若来源精选仍在后台运行（与 SQL 生成并行），先等它收尾：
        # 保证 sources_discovered 事件在 done 之前入队，前端不会在结果已交付
        # 后又回退到"发现来源"状态。已取消的任务视为已完成，跳过等待。
        if source_selection_task is not None and not source_selection_task.done():
            # 来源精选失败不影响主结果交付：吞掉任务异常，状态已写入 state。
            await asyncio.gather(source_selection_task, return_exceptions=True)
        # A preview event belongs to this SSE response.  Do not send its
        # terminal marker until the still-relevant preview tasks have either
        # produced their event or failed; otherwise the stream closes and a
        # late ``source_preview_ready`` is invisible to the requester.
        active_preview_tasks = [
            task for task, _, _ in pending_source_previews if not task.cancelled()
        ]
        if active_preview_tasks:
            await asyncio.gather(*active_preview_tasks, return_exceptions=True)
        artifact_refs = list(data.get("artifact_refs") or [])
        known_artifact_ids = {item.get("id") for item in artifact_refs if isinstance(item, dict)}

        def add_artifact_ref(artifact):
            if artifact and artifact.get("id") not in known_artifact_ids:
                artifact_refs.append(artifact)
                known_artifact_ids.add(artifact.get("id"))
        tenant_value = str(current_user.get("tenant_id") or "")
        username_value = str(current_user.get("username") or current_user.get("sub") or "")
        is_clarification = bool(
            data.get("clarification_required")
            or (data.get("context_resolution") or {}).get("action") == "clarify"
        )
        if (
            isinstance(data.get("data"), list)
            and not is_clarification
            and (data.get("data") or data.get("sql"))
        ):
            artifact = record_artifact(
                request.analysis_run_id,
                tenant_value,
                username_value,
                title=data.get("title") or "查询结果",
                data=data.get("data"),
                query_sql=data.get("sql"),
                step_logical_key="simple:query",
                is_truncated=bool(data.get("verification", {}).get("is_truncated")),
            )
            add_artifact_ref(artifact)
        public_sub_results = []
        for sub_result in data.get("sub_results") or []:
            public_sub_result = dict(sub_result) if isinstance(sub_result, dict) else sub_result
            if (
                isinstance(sub_result, dict)
                and isinstance(sub_result.get("data"), list)
                and not sub_result.get("error")
                and not sub_result.get("clarification_required")
                and not sub_result.get("skipped")
                and (sub_result.get("data") or sub_result.get("sql"))
            ):
                artifact = record_artifact(
                    request.analysis_run_id,
                    tenant_value,
                    username_value,
                    title=sub_result.get("title") or f"分析结果 {sub_result.get('id', '')}",
                    data=sub_result.get("data"),
                    query_sql=sub_result.get("sql"),
                    step_logical_key=f"subtask:{sub_result.get('id')}",
                    artifact_type="derived" if sub_result.get("execution") == "derived" else "table",
                )
                add_artifact_ref(artifact)
                if artifact:
                    public_sub_result["artifact_ref"] = artifact
                    public_sub_result["artifact_id"] = artifact.get("id")
                    # Durable runs expose rows through the paged artifact API.
                    # Keep only a bounded first paint in the terminal SSE event.
                    public_sub_result["data_preview"] = (sub_result.get("data") or [])[:20]
                    public_sub_result.pop("data", None)
            public_sub_results.append(public_sub_result)
        if "sub_results" in data:
            data = {**data, "sub_results": public_sub_results}
        if artifact_refs:
            data = {**data, "analysis_run_id": request.analysis_run_id, "artifact_refs": artifact_refs}
        queue.put_nowait({"type": "done", "data": public_result_payload(data)})
        complete_run(
            request.analysis_run_id,
            str(current_user.get("tenant_id") or ""),
            str(current_user.get("username") or current_user.get("sub") or ""),
            "分析已完成，结果已经就绪。",
        )
        await asyncio.sleep(0)

    async def emit_analysis_event(event_type: str, data: dict):
        """Push non-terminal user-facing analysis events."""
        renew_execution_lease()
        persist_pipeline_event(
            request.analysis_run_id,
            str(current_user.get("tenant_id") or ""),
            str(current_user.get("username") or current_user.get("sub") or ""),
            event_type,
            data,
        )
        queue.put_nowait({"type": event_type, "data": data})
        await asyncio.sleep(0)

    async def emit_agent_trajectory(target: str, evidence: str, decision: str, next_step: str):
        """Emit a decision record produced from this run's actual evidence.

        Unlike a fixed progress label, this records why the analysis chose its
        next action.  The client can render it as a live, inspectable execution
        trail and the durable analysis run keeps it after a refresh.
        """
        await emit_analysis_event("agent_trajectory", {
            "target": target,
            "evidence": evidence,
            "decision": decision,
            "next_step": next_step,
        })

    def emit_analysis_event_threadsafe(event_type: str, data: dict):
        renew_execution_lease()
        persist_pipeline_event(
            request.analysis_run_id,
            str(current_user.get("tenant_id") or ""),
            str(current_user.get("username") or current_user.get("sub") or ""),
            event_type,
            data,
        )
        loop.call_soon_threadsafe(queue.put_nowait, {"type": event_type, "data": data})

    async def emit_error(msg):
        """推送错误事件。"""
        queue.put_nowait({"type": "error", "msg": msg})
        await asyncio.sleep(0)

    async def _run_impl():
        nonlocal can_view_sql_payload, can_preview_sources, source_selection_task
        request_start_time = time.time()
        matched_rule_docs = []
        similar_items = []
        adaptive_results = []
        sql_generation_prompt = ""
        query_trace = QueryTrace()

        def add_total_elapsed(payload: dict):
            """为响应 payload 注入总耗时和调试信息。"""
            payload["total_elapsed_time"] = round(time.time() - request_start_time, 4)
            payload["matched_rules"] = matched_rule_docs
            payload["matched_experiences"] = similar_items
            payload["sql_generation_prompt"] = sql_generation_prompt
            payload["query_trace"] = query_trace.events
            return payload

        tenant_id = current_user["tenant_id"]
        username = current_user["username"]

        if request.analysis_run_id:
            lease_db = SessionLocal()
            try:
                acquired = try_acquire_run_lease(
                    lease_db, request.analysis_run_id, lease_owner, ttl_seconds=45
                )
            finally:
                lease_db.close()
            if not acquired:
                await emit_error("该分析任务已在另一个执行器中运行，请查看当前进度，避免重复执行。")
                return

        # ---- 获取租户配置 ----
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        tenant_settings = _tenant_effective_settings(db, tenant)
        template_definition = None
        template_guidance = ""
        active_run = get_owned_run(db, request.analysis_run_id, tenant_id, username) if request.analysis_run_id else None
        if active_run and active_run.template_version_id:
            template_version = db.query(AnalysisTemplateVersion).filter(
                AnalysisTemplateVersion.id == active_run.template_version_id
            ).first()
            if template_version:
                template_definition = template_version.definition or {}
                template_titles = [
                    str(step.get("title") or "分析步骤")
                    for step in template_definition.get("steps") or []
                ]
                if template_titles:
                    template_guidance = (
                        "\n【已审核模板的结构参考】\n"
                        f"建议覆盖这些业务步骤：{'、'.join(template_titles)}。"
                        "必须使用本次问题中的时间、范围和业务条件，禁止沿用模板来源运行的具体值。\n"
                    )
        role_policies = tenant_settings.get("rbac_policies", {}).get(current_user.get("role", ""), [])
        can_view_sql_payload = "view_sql" in role_policies
        can_preview_sources = (
            "view_source_preview" in role_policies
            or can_view_sql_payload
            or (
                tenant_settings.get("analysis_source_preview_for_analysts", True)
                and "ai_analysis" in role_policies
            )
        )
        mark_run_status(
            request.analysis_run_id,
            tenant_id,
            username,
            "DISCOVERING_SOURCES",
            "正在识别与问题相关的数据来源…",
        )
        rag_ddl_top_k = max(1, min(int(tenant_settings.get("rag_ddl_top_k", 8)), 20))
        rag_max_selected_sources = max(
            1,
            min(int(tenant_settings.get("rag_max_selected_sources", rag_ddl_top_k)), 20),
        )
        rag_vector_max_distance = max(
            0.01, min(float(tenant_settings.get("rag_vector_max_distance", 1.2)), 4.0)
        )
        rag_sql_min_relevance = max(
            0.0, min(float(tenant_settings.get("rag_sql_min_relevance", 0.35)), 1.0)
        )
        source_preview_max_columns = max(
            1, min(int(tenant_settings.get("analysis_source_preview_max_columns", 12)), 30)
        )

        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")

        # 选择 LLM：优先用户指定 > 租户默认 > 第一个可用
        target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        if not target_llm:
            raise HTTPException(status_code=400, detail="系统未配置可用大模型，请联系管理员。")

        user_bubble_tokens = get_token_count(request.query, target_llm["model"])
        request_token_usage = new_token_usage()
        request_token_usage["user"] = user_bubble_tokens
        llm_timeout_sec = max(5.0, min(float(tenant_settings.get("llm_timeout_sec", 100)), 600.0))
        llm_max_retries = max(0, min(int(tenant_settings.get("llm_max_retries", 0)), 2))
        new_client = OpenAI(
            api_key=target_llm["api_key"],
            base_url=target_llm["base_url"],
            timeout=llm_timeout_sec,
            max_retries=llm_max_retries,
        )
        planner_llm_id = str(tenant_settings.get("planner_llm_id") or "").strip()
        planner_llm = next((llm for llm in saved_llms if llm.get("id") == planner_llm_id), None)
        if not planner_llm:
            planner_llm = target_llm
        planner_client = (
            new_client
            if planner_llm is target_llm
            else OpenAI(
                api_key=planner_llm["api_key"],
                base_url=planner_llm["base_url"],
                timeout=llm_timeout_sec,
                max_retries=llm_max_retries,
            )
        )
        preview_semantic_llm_id = str(tenant_settings.get("preview_semantic_llm_id") or "").strip()
        preview_semantic_llm = next(
            (llm for llm in saved_llms if llm.get("id") == preview_semantic_llm_id), None
        )
        if not preview_semantic_llm:
            # Prefer an explicitly configured Flash-class asset for this
            # short structured extraction; otherwise reuse the planner model.
            preview_semantic_llm = next(
                (llm for llm in saved_llms if "flash" in str(llm.get("model") or "").lower()),
                planner_llm,
            )
        preview_semantic_timeout_sec = max(
            8.0,
            min(float(tenant_settings.get("preview_semantic_timeout_sec", 25)), 60.0),
        )
        preview_semantic_client = (
            new_client
            if preview_semantic_llm is target_llm
            else planner_client
            if preview_semantic_llm is planner_llm
            else OpenAI(
                api_key=preview_semantic_llm["api_key"],
                base_url=preview_semantic_llm["base_url"],
                timeout=min(llm_timeout_sec, preview_semantic_timeout_sec),
                max_retries=0,
            )
        )
        preview_semantics_enabled = bool(
            tenant_settings.get("analysis_source_preview_semantics_enabled", True)
        )

        # ---- 恢复/校验活跃数据源 ----
        # app_state 是进程内状态，服务重启后租户的 active_db_* 会丢失。
        # 在进入 RAG 前优先从持久化的默认数据源恢复，避免在空数据源上误判为“未训练表结构”。
        if not app_state.active_db_names.get(tenant_id):
            restore_candidates = _saved_data_source_candidates(tenant_settings)
            source, source_reason = _resolve_saved_data_source(tenant_settings)
            if restore_candidates:
                restore_failures = []
                restored_source = None
                for candidate_source, candidate_reason in restore_candidates:
                    if candidate_source is source:
                        candidate_reason = source_reason
                    query_trace.add("data_source_restore_started", {
                        "reason": candidate_reason,
                        "source": _mask_source_for_trace(candidate_source),
                    })
                    await emit_task("data_source_restore_started", "running", "正在恢复租户数据源连接…")
                    try:
                        restore_start = time.time()
                        from routers.database import _connect_with_source_config
                        await asyncio.to_thread(_connect_with_source_config, candidate_source, tenant_id)
                        restored_source = candidate_source
                        query_trace.add("data_source_restored", {
                            "source_id": candidate_source.get("id", ""),
                            "active_db_name": app_state.active_db_names.get(tenant_id, ""),
                            "active_db_type": app_state.active_db_types.get(tenant_id, ""),
                            "elapsed_ms": _elapsed_ms(restore_start),
                        })
                        await emit_task(
                            "data_source_restored",
                            "done",
                            f"数据源已连接：{app_state.active_db_names.get(tenant_id, '') or candidate_source.get('name', '')}",
                        )
                        break
                    except Exception as e:
                        err_msg = _get_source_error_message(e)
                        restore_failures.append(
                            f"{candidate_source.get('name') or candidate_source.get('id') or '未命名数据源'}：{err_msg}"
                        )
                        query_trace.add("data_source_restore_failed", {
                            "source": _mask_source_for_trace(candidate_source),
                            "error": err_msg,
                        })
                        await emit_task("data_source_restore_failed", "error", f"数据源恢复失败：{err_msg}")

                if restored_source:
                    source = restored_source
                else:
                    err_msg = "；".join(restore_failures) or "没有可用的数据源候选"
                    log_sql_failure_sample(
                        tenant_id=tenant_id,
                        username=username,
                        query=request.query,
                        dialect=source.get("db_type", "") if source else "",
                        error=f"数据源恢复失败: {err_msg}",
                        sql=None,
                        query_trace=query_trace.events,
                    )
                    await emit_done(add_total_elapsed({
                        "title": "数据源未连接",
                        "message": f"当前租户保存的数据源均无法自动恢复连接：{err_msg}。请先到数据源管理重新连接或切换数据源。",
                        "sql": None,
                        "data": [],
                        "error": f"数据源恢复失败: {err_msg}",
                        "chart_suggestion": "text_only",
                        "suggestions": [],
                        "thought_process": "",
                        "token_usage": {"user": user_bubble_tokens, "ai": 0},
                    }))
                    return
            else:
                query_trace.add("data_source_missing", {"reason": source_reason})
                await emit_task("data_source_missing", "error", "当前租户未连接数据源，也没有可自动恢复的数据源。")
                log_sql_failure_sample(
                    tenant_id=tenant_id,
                    username=username,
                    query=request.query,
                    dialect="",
                    error="当前租户未配置可用数据源",
                    sql=None,
                    query_trace=query_trace.events,
                )
                await emit_done(add_total_elapsed({
                    "title": "数据源未连接",
                    "message": "当前租户未连接数据源，也没有可自动恢复的已保存数据源。请先到数据源管理连接或切换数据源。",
                    "sql": None,
                    "data": [],
                    "error": "当前租户未配置可用数据源",
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "thought_process": "",
                    "token_usage": {"user": user_bubble_tokens, "ai": 0},
                }))
                return

        # ---- 初始化租户 VN 实例 ----
        tenant_vn = app_state.get_vn(tenant_id)
        business_kb_vn = app_state.get_business_kb_vn(tenant_id)
        global_business_kb_vn = app_state.get_global_business_kb_vn()
        global_sql_vn = app_state.get_global_sql_vn()
        vn_temperature = float(tenant_settings.get("temperature", 0.1))
        _apply_vn_llm_config(tenant_vn, new_client, target_llm["model"], vn_temperature)
        _apply_vn_llm_config(business_kb_vn, new_client, target_llm["model"], vn_temperature)
        _apply_vn_llm_config(global_business_kb_vn, new_client, target_llm["model"], vn_temperature)
        _apply_vn_llm_config(global_sql_vn, new_client, target_llm["model"], vn_temperature)

        active_db_name = app_state.active_db_names.get(tenant_id, "")
        active_db_type = app_state.active_db_types.get(tenant_id) or tenant_vn.config.get("dialect", "sqlite")
        tenant_vn.dialect = active_db_type
        tenant_vn.config['dialect'] = active_db_type
        business_kb_vn.dialect = active_db_type
        business_kb_vn.config['dialect'] = active_db_type

        active_source_id = str(tenant_settings.get("default_data_source_id") or "")
        migrated_source_ids = get_migrated_source_ids(tenant.settings if tenant else tenant_settings)
        if active_source_id and active_source_id not in migrated_source_ids:
            try:
                await asyncio.to_thread(
                    app_state.migrate_documentation_to_business_kb,
                    tenant_id,
                    tenant_vn,
                )
                if tenant:
                    mark_source_migrated(db, tenant, active_source_id)
                    tenant_settings = _tenant_effective_settings(db, tenant)
            except Exception as e:
                logger.warning(
                    "业务知识库一次性迁移失败，跳过本次自动迁移",
                    tenant_id=tenant_id,
                    source_id=active_source_id,
                    error=str(e),
                )

        # 注入数据隔离条件：优先使用租户配置的业务 CustomerId。
        normalized_customer_id = resolve_tenant_customer_id(tenant)
        if normalized_customer_id:
            tenant_vn.config['isolation_customer_id'] = normalized_customer_id
            tenant_vn.isolation_customer_id = normalized_customer_id
            tenant_vn.config['isolation_field_name'] = 'CustomerId'
            tenant_vn.isolation_field_name = 'CustomerId'
            print(f"[数据隔离] 已为租户 {tenant_id} 准备底层安全网关，拦截条件：CustomerId = {normalized_customer_id}")

        selected_llm_id = request.llm_id or default_id or target_llm.get("id", "")
        query_context = QueryContext(
            tenant_id=tenant_id,
            username=username,
            role=current_user.get("role", ""),
            active_db_name=active_db_name,
            active_db_type=active_db_type,
            selected_llm_id=selected_llm_id,
            llm_model=target_llm["model"],
            isolation_customer_id=normalized_customer_id,
            original_query=request.query,
            rewritten_query=request.query,
            force_refresh=getattr(request, 'force_refresh', False),
        )
        query_trace.add("query_context_ready", query_context.to_trace())
        await emit_task(
            "query_context_ready",
            "done",
            f"已进入 {active_db_name or '当前'} 数据源，模型 {target_llm['model']} 准备就绪。",
            query_context.to_trace(),
        )

        # SQL Generator 只负责生成 SQL，不注入自然语言回答风格偏好。
        # 点赞/点踩偏好属于结果展示层；放进 SQL Prompt 会增加 token、制造输出目标冲突。
        # 保留 build_feedback_instruction() 供其它展示链路复用，但这里不再读取反馈文件。
        feedback_instruction = ""

        # ====== 语义上下文消解 ======
        # 有历史时统一交给规划模型消解指代、继承和歧义，不再以关键词
        # 决定是否为追问。首轮问题无需额外模型调用。
        actual_search_query = request.query
        context_str = ""
        previous_sql_context = None
        context_resolution = {
            "action": "independent",
            "inherited": [],
            "overridden": [],
            "fallback": False,
        }
        context_resolution_public = context_resolution.copy()
        if request.history:
            context_text = compact_history_for_context_gate(
                request.history,
                max_turns=min(tenant_settings.get("context_len", 4), 4),
                include_sql=False,
            )
            context_str = f"【历史对话上下文】\n{context_text}\n================\n" if context_text else ""
            resolution_start = time.time()
            context_resolution = await asyncio.to_thread(
                resolve_conversational_query,
                client=planner_client,
                model=planner_llm["model"],
                query=request.query,
                context=context_text,
            )
            if context_resolution.get("response") is not None:
                add_token_usage(
                    request_token_usage,
                    extract_llm_token_usage(
                        context_resolution["response"],
                        context_resolution.get("prompt", ""),
                        context_resolution.get("content", ""),
                        planner_llm["model"],
                    ),
                )
            if context_resolution.get("action") == "follow_up":
                previous_sql_context = get_latest_successful_sql_context(request.history)
            context_resolution_public = {
                key: context_resolution.get(key)
                for key in (
                    "action", "standalone_question", "inherited", "overridden",
                    "clarification", "fallback", "error",
                )
            }
            actual_search_query = context_resolution.get("standalone_question") or request.query
            query_trace.add("context_resolution", {
                "action": context_resolution.get("action"),
                "inherited": context_resolution.get("inherited") or [],
                "overridden": context_resolution.get("overridden") or [],
                "fallback": bool(context_resolution.get("fallback")),
                "error": str(context_resolution.get("error") or "")[:200],
                "history_count": len(request.history or []),
                "previous_sql_included": previous_sql_context is not None,
                "elapsed_ms": _elapsed_ms(resolution_start),
            })
            if context_resolution.get("action") == "clarify":
                clarification = context_resolution.get("clarification") or "为了准确查询，您希望基于哪一项上轮结果继续分析？"
                await emit_task(
                    "context_gate", "done", "发现当前问题存在多个可能的上下文，已请求澄清。",
                    {"action": "clarify", "inherited": context_resolution.get("inherited") or []},
                )
                await emit_done(add_total_elapsed({
                    "title": "需要确认分析范围",
                    "message": clarification,
                    "sql": None,
                    "data": [],
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "thought_process": "",
                    "standalone_question": "",
                    "query_summary": "",
                    "context_resolution": context_resolution_public,
                    "token_usage": request_token_usage,
                }))
                return
        query_trace.add("context_gate", {
            "use_context": bool(request.history),
            "reason": context_resolution.get("action", "independent"),
            "source": "semantic_resolver" if request.history else "no_history",
            "history_count": len(request.history or []),
        })
        _cg_action = context_resolution.get("action") or "independent"
        _cg_inherited = context_resolution.get("inherited") or []
        _cg_overridden = context_resolution.get("overridden") or []
        await emit_task(
            "context_gate", "done",
            (
                "已确认本轮为独立问题，不依赖任何历史结果。"
                if _cg_action == "independent"
                else (
                    f"已从历史继承 {len(_cg_inherited)} 项业务上下文（{_join_preview(_cg_inherited)}）"
                    f"{f'，并覆盖 {len(_cg_overridden)} 项旧值' if _cg_overridden else ''}"
                    f"{'，已附带最近一条成功 SQL' if previous_sql_context else ''}，按追问处理。"
                )
            ),
            {
                "action": _cg_action,
                "inherited": _cg_inherited,
                "overridden": _cg_overridden,
                "previous_sql_included": previous_sql_context is not None,
            },
        )
        query_context.rewritten_query = actual_search_query
        query_trace.add("intent_rewritten", {
            "original_query": request.query,
            "rewritten_query": actual_search_query,
            "changed": actual_search_query != request.query,
        })
        await emit_task(
            "intent_rewritten",
            "done",
            (
                f"问题已重写为可独立检索的完整语义：{actual_search_query}。"
                if actual_search_query != request.query
                else "问题语义完整，无需改写，按原文直接检索。"
            ),
            {"rewritten_query": actual_search_query, "changed": actual_search_query != request.query,
             "context_resolution": context_resolution_public},
        )

        # ---- 缓存 Key 构建 ----
        question_cache_key = build_question_cache_key(
            tenant_id=tenant_id,
            db_name=active_db_name,
            llm_id=selected_llm_id,
            question=actual_search_query
        )

        # ====== RAG 混合检索增强 ======
        retrieved_context = RetrievedContext()
        keyword_docs_start = time.time()
        keyword_docs_cache = list(dict.fromkeys(
            _load_keyword_docs_from_training_data(global_business_kb_vn, username, tenant_id)
            + _load_keyword_docs_from_training_data(business_kb_vn, username, tenant_id)
        ))
        query_trace.add("keyword_docs_loaded", {
            "doc_count": len(keyword_docs_cache or []),
            "elapsed_ms": _elapsed_ms(keyword_docs_start),
        })

        try:
            # 召回并过滤业务规则（直接调用过滤逻辑，不 monkey-patch 单例）
            rules_start = time.time()
            logger.info(
                "rag_rule_retrieval_input",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                keyword_corpus_count=len(keyword_docs_cache),
                configured_top_k=8,
                prompt_top_k=3,
            )
            _raw_docs = []
            _raw_docs.extend(global_business_kb_vn.get_related_documentation(question=actual_search_query) or [])
            _raw_docs.extend(business_kb_vn.get_related_documentation(question=actual_search_query) or [])
            _valid_vector_docs = _filter_rule_docs_by_scope(_raw_docs, username, tenant_id)
            logger.info(
                "rag_rule_vector_output",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                raw_rule_count=len(_raw_docs),
                **build_rule_log_payload(
                    _valid_vector_docs,
                    query=actual_search_query,
                    vector_docs=_valid_vector_docs,
                ),
            )
            matched_rule_docs = hybrid_retrieve_rule_docs(
                query=actual_search_query,
                vector_docs=_valid_vector_docs,
                keyword_corpus_docs=keyword_docs_cache,
                max_items=8,
            ) or []
            logger.info(
                "rag_rule_hybrid_output",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                prompt_top_k=3,
                **build_rule_log_payload(
                    matched_rule_docs,
                    query=actual_search_query,
                    vector_docs=_valid_vector_docs,
                ),
            )
            retrieved_context.rule_docs = matched_rule_docs
            forced_table_candidates = set()
            forbidden_table_candidates = set()
            prompt_rule_docs = list(matched_rule_docs[:3])
            retrieved_context.retrieval_quality["rules"] = estimate_rule_retrieval_quality(
                actual_search_query,
                prompt_rule_docs,
                _valid_vector_docs,
            )
            if ENABLE_RULE_STRICT_TABLE_CHECK:
                forced_table_candidates, forbidden_table_candidates = extract_rule_table_constraints(prompt_rule_docs)
                if forced_table_candidates:
                    print(f"[规则约束] 命中强规则候选表: {sorted(forced_table_candidates)}")
                if forbidden_table_candidates:
                    print(f"[规则约束] 命中禁止使用表: {sorted(forbidden_table_candidates)}")
            retrieved_context.forced_table_candidates = forced_table_candidates
            retrieved_context.forbidden_table_candidates = forbidden_table_candidates

            # 构建 Top 3 规则提示
            matched_rules_prompt = build_matched_rules_prompt(prompt_rule_docs, max_items=3)
            retrieved_context.rule_prompt = matched_rules_prompt
            query_trace.add("rules_retrieved", {
                "rule_count": len(matched_rule_docs),
                "prompt_rule_count": min(3, len(matched_rule_docs)),
                "forced_tables": sorted(forced_table_candidates),
                "forbidden_tables": sorted(forbidden_table_candidates),
                "elapsed_ms": _elapsed_ms(rules_start),
            })
            _rule_names = _join_preview([f"《{_brief_rule_name(rule)}》" for rule in prompt_rule_docs])
            _rule_constraint_note = ""
            if forced_table_candidates:
                _rule_constraint_note = f"；必须使用的表：{_join_preview(sorted(forced_table_candidates))}"
            if forbidden_table_candidates:
                _rule_constraint_note += f"；明确禁止的表：{_join_preview(sorted(forbidden_table_candidates))}"
            await emit_task(
                "rules_retrieved",
                "running",
                (
                    f"召回 {len(matched_rule_docs)} 条业务规则，前 {min(3, len(matched_rule_docs))} 条进入提示词"
                    f"{f'：{_rule_names}' if _rule_names else ''}{_rule_constraint_note}。"
                ),
                {
                    "rule_count": len(matched_rule_docs),
                    "prompt_rule_count": min(3, len(matched_rule_docs)),
                    "rules": [{"title": _brief_rule_name(rule), "snippet": str(rule)[:120]} for rule in prompt_rule_docs],
                    "forced_tables": sorted(forced_table_candidates),
                    "forbidden_tables": sorted(forbidden_table_candidates),
                },
            )

            # ---- 数据库方言约束 ----
            dialect_rule = ""
            if active_db_type == "mysql":
                dialect_rule = """
            - 【MySQL 5.7 限制】：你当前连接的是 MySQL 低版本，【绝对禁止】使用 CTE (WITH 语句) 以及 LAG、LEAD、OVER、PARTITION BY、RANK 等任何窗口函数！请务必使用传统的 LEFT JOIN 或子查询来实现。
                """
            elif active_db_type == "clickhouse":
                # 常见 MySQL -> ClickHouse 函数误写、中文别名引用、JOIN SETTINGS 等，
                # 已由 fix_clickhouse_sql() + EXPLAIN SYNTAX 做确定性修正/校验。
                # Prompt 仅保留会影响模型业务结构选择的高价值约束，减少重复 token。
                dialect_rule = """
            - 数据库为 ClickHouse，只生成 ClickHouse 可执行 SQL，不要照搬 MySQL 专属语法。
            - 表名、列名严格使用 DDL 中的真实拼写；SELECT 非聚合字段必须满足 GROUP BY 要求。
            - SELECT 展示别名不要在 WHERE/JOIN/GROUP BY 中引用；这些位置使用原始表达式或内层英文别名。
            - 优先使用 JOIN，避免依赖复杂关联子查询；需要集合合并时优先使用 UNION ALL。
                """

            # ---- 最终展示列别名规则（按数据库方言区分）----
            output_alias_quote = '"' if active_db_type in {"postgresql", "sqlite"} else "`"
            final_output_alias_rule = f"""
            - 最外层 SELECT 的用户展示字段必须使用清晰中文别名，并用 {output_alias_quote}中文列名{output_alias_quote} 引用；内部计算可用英文别名。
            - WHERE / JOIN / GROUP BY / HAVING 不使用中文展示别名，使用原始字段、表达式或内层英文别名。
            """

            # ---- 时间函数示例（按数据库方言区分）----
            if active_db_type == "clickhouse":
                time_func_examples = """
              · 本月起点：`toStartOfMonth(today())`
              · 近6个月下界：`subtractMonths(today(), 6)`
              · 近90天下界：`subtractDays(today(), 90)`
              · 近一年下界：`subtractYears(today(), 1)`
              · 今天：`today()`，昨天：`yesterday()`"""
            elif active_db_type == "postgresql":
                time_func_examples = """
              · 本月起点：`DATE_TRUNC('month', NOW())`
              · 近6个月下界：`NOW() - INTERVAL '6 months'`
              · 近90天下界：`NOW() - INTERVAL '90 days'`
              · 近一年下界：`NOW() - INTERVAL '1 year'`
              · 今天：`CURRENT_DATE`，昨天：`CURRENT_DATE - 1`"""
            elif active_db_type == "sqlite":
                time_func_examples = """
              · 本月起点：`date('now', 'start of month')`
              · 近6个月下界：`date('now', '-6 months')`
              · 近90天下界：`date('now', '-90 days')`
              · 近一年下界：`date('now', '-1 year')`
              · 今天：`date('now')`，昨天：`date('now', '-1 day')`"""
            else:
                # mysql 及其他兼容 MySQL 语法的数据库
                time_func_examples = """
              · 本月起点：`DATE_FORMAT(NOW(), '%Y-%m-01')`
              · 近6个月下界：`DATE_SUB(NOW(), INTERVAL 6 MONTH)`
              · 近90天下界：`DATE_SUB(NOW(), INTERVAL 90 DAY)`
              · 近一年下界：`DATE_SUB(NOW(), INTERVAL 1 YEAR)`
              · 今天：`CURDATE()`，昨天：`DATE_SUB(CURDATE(), INTERVAL 1 DAY)`"""

            # 数据物理隔离红线
            isolation_prompt = f"""
            【租户隔离（P0）】
            当前租户 CustomerId = '{normalized_customer_id}'。涉及带 CustomerId 的业务表时必须按该租户过滤；
            子查询中的实体表也要保持隔离，OR 业务条件必须加括号。系统执行前还会通过 AST 自动注入并复核该条件。
            """

            # 只保留业务时区下的日期，避免秒级时间戳每次改写 prompt。
            current_date_str = datetime.datetime.now().strftime("%Y-%m-%d")
            clarify_instruction = f"""
            {isolation_prompt}

            【时间规则】
            当前业务日期（Asia/Taipei）：{current_date_str}。仅用于理解相对时间，禁止把该日期硬编码进 SQL。

            - 【相对时间词 → 必须用 SQL 动态函数】：当用户使用"今天"、"本月"、"今年"、"昨天"、"近N天"、"最近N个月"、"近一年"等相对时间词时，
              必须使用当前数据库（{active_db_type}）的原生动态时间函数，范例如下：{time_func_examples}
            - 【用户明确指定日期 → 可以使用固定值】：当用户在问题中说了具体日期（如"查询2024年1月的数据"、"统计3月15日到4月20日"），直接使用该具体日期即可。
            绝不能用你训练知识中的旧时间（如2024年）代替用户未指定的时间范围！

            【当前数据库方言与展示约束】
            {dialect_rule}
            {final_output_alias_rule}
            """

            # 获取相关表 DDL
            # 语义鸿沟问题：业务词（如"活跃会员"）不出现在 DDL 文本里，向量检索无法
            # 直接命中正确的表。解决方案：先从知识库里找最相似的 SQL 示例，这些示例
            # 已经编码了"业务问题 → 正确表"的映射。用示例里的表名作为 DDL 检索的补充
            # 线索，打破 filter_similar_sql_items 的循环依赖。
            ddl_corpus = _load_ddl_docs_from_training_data(tenant_vn)
            available_ddl_tables = extract_table_names_from_ddl("\n\n".join(ddl_corpus))
            current_schema_fingerprint = schema_fingerprint(ddl_corpus)
            _early_sql_items = (
                None
                if getattr(request, "force_refresh", False)
                else get_cached_rag_similar(question_cache_key)
            )
            if _early_sql_items is None:
                try:
                    _early_sql_items = merge_sql_search_items(
                        retrieve_similar_question_sql(
                            tenant_vn,
                            actual_search_query,
                            max_distance=rag_vector_max_distance,
                            store_scope="local",
                        ),
                        retrieve_similar_question_sql(
                            global_sql_vn,
                            actual_search_query,
                            max_distance=rag_vector_max_distance,
                            store_scope="global",
                            tenant_id=tenant_id,
                            data_source_id=active_source_id,
                            dialect=active_db_type,
                        ),
                    )
                    set_cached_rag_similar(question_cache_key, _early_sql_items)
                except Exception:
                    _early_sql_items = []
            _early_sql_items = filter_sql_items_by_applicability(
                _early_sql_items or [],
                tenant_id=tenant_id,
                db_name=active_db_name,
                dialect=active_db_type,
                current_schema_fingerprint=current_schema_fingerprint,
                data_source_id=active_source_id,
                current_ddl=ddl_corpus,
            )

            # 两个独立来源并行补充，互为保障：
            # 来源A：命中的业务规则文档里显式标注的表名（人工编写、语义明确，
            #        此时 matched_rule_docs 已检索完毕，直接可用）。包含强规则候选表，
            #        避免规则要求使用某表但 DDL 向量召回因注释稀疏漏掉该表。
            _rule_supplemental_tables = extract_rule_referenced_tables(
                prompt_rule_docs,
                max_docs=3,
                available_table_names=available_ddl_tables,
            )
            _rule_supplemental_tables.update(forced_table_candidates or set())
            # 来源B：已匹配的 SQL 示例里引用的表名（直接编码"问题→表"映射，
            #        弥补规则文档未明确提及、但历史 SQL 用过的表）
            _relevant_early_sql_items = rerank_sql_items(
                actual_search_query,
                _early_sql_items,
                max_items=3,
                min_relevance=rag_sql_min_relevance,
            )
            _sql_supplemental_tables = collect_tables_from_sql_examples(
                _relevant_early_sql_items,
                active_db_type,
            )
            _supplemental_tables = _rule_supplemental_tables | _sql_supplemental_tables
            _required_supplemental_tables = (
                set(forced_table_candidates or set()) | _sql_supplemental_tables
            ) & available_ddl_tables
            _supplemental_evidence_quality = max(
                retrieved_context.retrieval_quality.get("rules", 0.0)
                if _rule_supplemental_tables else 0.0,
                estimate_similar_sql_quality(actual_search_query, _relevant_early_sql_items)
                if _sql_supplemental_tables else 0.0,
            )

            ddl_start = time.time()
            logger.info(
                "rag_ddl_retrieval_input",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                configured_top_k=rag_ddl_top_k,
                vector_max_distance=rag_vector_max_distance,
                ddl_corpus_count=len(ddl_corpus),
                rule_supplemental_tables=sorted(_rule_supplemental_tables),
                sql_supplemental_tables=sorted(_sql_supplemental_tables),
                required_supplemental_tables=sorted(_required_supplemental_tables),
            )
            vector_related_ddl = retrieve_related_ddl_multi_intent(
                tenant_vn,
                actual_search_query,
                max_distance=rag_vector_max_distance,
            )
            vector_log_payload = build_ddl_log_payload(vector_related_ddl or "")
            logger.info(
                "rag_ddl_vector_output",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                **vector_log_payload,
            )
            related_ddl = hybrid_retrieve_ddl(
                query=actual_search_query,
                vector_ddl=vector_related_ddl or "",
                ddl_corpus=ddl_corpus,
                max_items=rag_ddl_top_k,
                supplemental_table_names=_supplemental_tables or None,
                required_table_names=_required_supplemental_tables or None,
            )
            hybrid_log_payload = build_ddl_log_payload(related_ddl or "")
            logger.info(
                "rag_ddl_hybrid_output",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                **hybrid_log_payload,
            )
            retrieved_context.ddl = related_ddl or ""
            retrieved_context.retrieval_quality["ddl"] = estimate_ddl_retrieval_quality(
                actual_search_query,
                related_ddl or "",
                vector_related_ddl or "",
                _supplemental_tables,
                _supplemental_evidence_quality,
            )
            if not related_ddl:
                retrieved_context.missing_slots.append("ddl")
            query_trace.add("ddl_retrieved", {
                "ddl_chars": len(related_ddl or ""),
                "vector_ddl_chars": vector_log_payload["ddl_chars"],
                "ddl_corpus_count": len(ddl_corpus),
                "configured_top_k": rag_ddl_top_k,
                "quality": retrieved_context.retrieval_quality.get("ddl", 0.0),
                "tables_with_customer_id": sorted(extract_tables_with_column_from_ddl(related_ddl or "")),
                "table_count": len(extract_table_names_from_ddl(related_ddl or "")),
                "elapsed_ms": _elapsed_ms(ddl_start),
            })
            _retrieved_tables = extract_ranked_table_names_from_ddl(related_ddl or "")
            _isolation_tables = sorted(extract_tables_with_column_from_ddl(related_ddl or ""))
            await emit_task(
                "ddl_retrieved",
                "done",
                (
                    f"召回 {len(_retrieved_tables)} 张相关表结构：{_join_preview(_retrieved_tables)}。"
                    f"{f'其中 {_join_preview(_isolation_tables)} 带租户隔离字段 CustomerId，生成 SQL 后将强制注入隔离条件。' if _isolation_tables else ''}"
                ),
                {
                    "ddl_chars": len(related_ddl or ""),
                    "table_count": len(_retrieved_tables),
                    "tables": _retrieved_tables,
                    "tenant_isolation_tables": _isolation_tables,
                },
            )

            rag_source_candidates = discover_sources_from_ddl(
                related_ddl or "",
                can_view_physical=can_view_sql_payload,
                dialect=active_db_type,
            )
            all_source_candidates = enrich_source_candidates(
                related_ddl or "",
                rag_source_candidates,
                active_db_type,
            )
            _candidate_names = _join_preview(
                [str(s.get("display_name") or s.get("source_key")) for s in all_source_candidates]
            )
            await emit_progress(
                "selecting_sources",
                f"RAG 召回 {len(all_source_candidates)} 个候选来源{f'：{_candidate_names}' if _candidate_names else ''}。正在用 LLM 按问题语义过滤，只保留 RAG 召回 ∩ LLM 精选的交集…",
            )
            source_selection_start = time.time()
            # ===== P0-2：在 SQL 生成前完成来源精选，用精选表收窄 SQL 的表源 =====
            # 原先精选与 SQL 生成并行，导致 SQL 直接使用未经筛选的 RAG 全量候选表，
            # "RAG 表不准"无法被精选纠正。这里改为：先精选 → 收窄 DDL → 再生成。
            # 来源和字段优先由 LLM 精选，保证不同业务问题可以动态适配字段。
            # 注意：精选只能从 RAG 召回里挑子集——能去噪，但不能补回 RAG 漏掉的表；
            # "业务词不在 DDL 文本"的语义鸿沟仍要靠业务术语→表索引（P1）才能根治。
            source_selection_state: dict = {
                "candidates": None,
                "response": None,
                "previewed_keys": None,
            }
            try:
                from routers.complex_engine import heuristic_is_simple as _heuristic_is_simple
            except Exception:
                _heuristic_is_simple = lambda q: False
            _template_step_count = len((template_definition or {}).get("steps") or [])
            _run_simple_fast = _template_step_count <= 1 and _heuristic_is_simple(actual_search_query)
            logger.info(
                "rag_source_selection_input",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                candidates=[{
                    "source_key": item.get("source_key"),
                    "business_name": (item.get("semantic_card") or {}).get("business_name")
                        or item.get("display_name"),
                    "columns": item.get("selection_columns") or [],
                    "semantic_card": item.get("semantic_card") or {},
                } for item in all_source_candidates],
                forced_tables=sorted(forced_table_candidates),
                forbidden_tables=sorted(forbidden_table_candidates),
                max_sources=rag_max_selected_sources,
            )
            try:
                sel_candidates, sel_response = await asyncio.to_thread(
                    select_relevant_sources,
                    client=planner_client,
                    model=planner_llm["model"],
                    question=actual_search_query,
                    candidates=all_source_candidates,
                    forced_tables=forced_table_candidates,
                    forbidden_tables=forbidden_table_candidates,
                    max_sources=rag_max_selected_sources,
                    max_relevant_fields=source_preview_max_columns,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "source_selection_failed",
                    error_type=type(exc).__name__,
                    error=str(exc)[:500],
                )
                sel_candidates, sel_response = [], None
            source_selection_state["candidates"] = sel_candidates
            source_selection_state["response"] = sel_response
            selection_mode = "llm" if sel_response is not None else (
                "deterministic_fallback" if sel_candidates else "none"
            )
            logger.info(
                "rag_source_selection_output",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                selection_mode=selection_mode,
                selected_sources=[{
                    "source_key": item.get("source_key"),
                    "matched_fields": item.get("matched_fields") or [],
                    "reason": item.get("reason"),
                    "confidence": item.get("confidence"),
                } for item in sel_candidates],
            )

            # 用精选表收窄 SQL 生成的 DDL 表源；精选为空（LLM 失败/候选为空）时回退到 RAG 全量。
            # 若已精选表却无法映射回 DDL，保留空结果交给后续质量闸门拦截，不再静默回退。
            _selected_source_keys = {
                str(c.get("source_key") or "").lower().split(".")[-1].strip("`\"[]")
                for c in (sel_candidates or [])
                if c.get("source_key")
            }
            sql_related_ddl = related_ddl or ""
            if _selected_source_keys:
                sql_related_ddl = _filter_ddl_to_tables(sql_related_ddl, _selected_source_keys)
            prompt_ddl_log_payload = build_ddl_log_payload(sql_related_ddl or "")
            logger.info(
                "rag_prompt_ddl_output",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                selected_tables=sorted(_selected_source_keys),
                selection_mode=selection_mode,
                **prompt_ddl_log_payload,
            )
            query_trace.add("sql_ddl_narrowed", {
                "selected_table_count": len(_selected_source_keys),
                "selection_mode": selection_mode,
                "full_ddl_chars": len(related_ddl or ""),
                "narrowed_ddl_chars": len(sql_related_ddl or ""),
                "narrowed_tables": prompt_ddl_log_payload["tables"],
            })

            # 来源展示与样本预览仍走后台，不阻塞 SQL 生成；emit_done 会先等待它，
            # 保证 sources_discovered 先于 done 入队。
            async def _run_source_previews_in_background():
                # 用户已中断则不再发布来源
                if is_run_interrupted(request.analysis_run_id, tenant_id, username):
                    return

                await emit_agent_trajectory(
                    "确认可用于回答问题的业务来源",
                    f"RAG 召回 {len(all_source_candidates)} 个候选，按问题语义选出 {len(sel_candidates)} 个优先验证来源。",
                    "先并行准备少量候选的脱敏样本，让用户和 Agent 都能尽早核对业务口径。",
                    "读取来源字段并生成受租户隔离约束的验证样本。",
                )
                query_trace.add("sources_selected", {
                    "rag_candidate_count": len(all_source_candidates),
                    "selected_count": len(sel_candidates),
                    "selected_keys": [item.get("source_key") for item in sel_candidates],
                    "selection_mode": selection_mode,
                    "elapsed_ms": _elapsed_ms(source_selection_start),
                })
                if not can_preview_sources:
                    for candidate in sel_candidates:
                        candidate["preview_status"] = "restricted"
                pub_sources = record_sources(
                    request.analysis_run_id,
                    tenant_id,
                    username,
                    sel_candidates,
                )
                # Only the RAG ∩ LLM intersection is published. Start its safe
                # previews immediately; later SQL generation/verification does
                # not gate the user's ability to open a listed source.
                previewed_keys = set()
                for candidate, public_source in zip(sel_candidates, pub_sources):
                    source_key = str(candidate.get("source_key") or "").lower()
                    previewed_keys.add(source_key)
                    task = asyncio.create_task(prepare_source_preview(candidate, public_source))
                    pending_source_previews.append((task, str(public_source.get("id") or ""), source_key))
                source_selection_state["previewed_keys"] = previewed_keys
                await emit_analysis_event("sources_discovered", {
                    "run_id": request.analysis_run_id,
                    "sources": pub_sources,
                    "non_blocking": True,
                    "message": f"已找到 {len(pub_sources)} 个可能相关的数据来源，正在读取脱敏样本并核对实际用途。",
                })

                mark_run_status(
                    request.analysis_run_id,
                    tenant_id,
                    username,
                    "PLANNING",
                    "相关数据来源已展示，正在自动规划分析步骤…",
                )

            source_selection_task = asyncio.create_task(_run_source_previews_in_background())

            async def prepare_source_preview(candidate: dict, public_source: dict):
                source_id = public_source.get("id")
                if not source_id or not can_preview_sources:
                    return
                preview_start = time.time()
                try:
                    physical_name = candidate.get("internal_physical_name") or candidate.get("source_key") or ""
                    metadata_df = await asyncio.to_thread(
                        execute_sql_with_timeout,
                        tenant_vn,
                        build_source_preview_metadata_sql(physical_name, active_db_type),
                        min(float(tenant_settings.get("timeout", 30)), 5.0),
                        SOURCE_PREVIEW_EXECUTOR,
                        request.analysis_run_id,
                        lambda: is_run_interrupted(request.analysis_run_id, tenant_id, username),
                    )
                    spec = build_source_preview_spec_from_columns(
                        physical_name,
                        [str(column) for column in metadata_df.columns],
                        active_db_type,
                        normalized_customer_id,
                        question=actual_search_query,
                        preferred_columns=candidate.get("matched_fields") or [],
                        max_columns=source_preview_max_columns,
                        max_rows=20,
                    )
                except Exception as metadata_error:
                    spec = None
                    logger.warning(
                        "source_preview_metadata_unavailable",
                        source_id=source_id,
                        source_type=candidate.get("source_type"),
                        dialect=active_db_type,
                        error_type=type(metadata_error).__name__,
                        error=str(metadata_error)[:500],
                    )
                if not spec:
                    elapsed_ms = _elapsed_ms(preview_start)
                    mark_source_preview(
                        request.analysis_run_id,
                        tenant_id,
                        username,
                        source_id,
                        status="failed",
                        message="该来源暂时无法生成安全预览，不影响主分析。",
                    )
                    query_trace.add("source_preview_failed", {
                        "source_id": source_id,
                        "reason": "safe_preview_spec_unavailable",
                        "source_type": candidate.get("source_type"),
                        "elapsed_ms": elapsed_ms,
                    })
                    logger.warning(
                        "source_preview_spec_unavailable",
                        source_id=source_id,
                        source_type=candidate.get("source_type"),
                        dialect=active_db_type,
                        elapsed_ms=elapsed_ms,
                    )
                    await emit_analysis_event("source_preview_ready", {
                        "source_id": source_id,
                        "preview_status": "failed",
                        "message": "该来源暂时无法生成安全预览，不影响主分析。",
                    })
                    return
                try:
                    df_preview = await asyncio.to_thread(
                        execute_sql_with_timeout,
                        tenant_vn,
                        spec.sql,
                        min(float(tenant_settings.get("timeout", 30)), 10.0),
                        SOURCE_PREVIEW_EXECUTOR,
                        request.analysis_run_id,
                        lambda: is_run_interrupted(request.analysis_run_id, tenant_id, username),
                    )
                    raw_preview_rows = mask_source_preview_rows(
                        dataframe_to_json_records(df_preview),
                        can_view_sensitive="view_sensitive_preview" in role_policies,
                    )
                    column_labels = {column: column for column in spec.selected_columns}
                    describe_records = []
                    describe_sql = build_source_preview_describe_sql(physical_name, active_db_type)
                    if describe_sql:
                        try:
                            describe_df = await asyncio.to_thread(
                                execute_sql_with_timeout,
                                tenant_vn,
                                describe_sql,
                                min(float(tenant_settings.get("timeout", 30)), 5.0),
                                SOURCE_PREVIEW_EXECUTOR,
                                request.analysis_run_id,
                                lambda: is_run_interrupted(request.analysis_run_id, tenant_id, username),
                            )
                            describe_records = dataframe_to_json_records(describe_df)
                            column_labels = source_preview_column_labels(
                                describe_records, spec.selected_columns
                            )
                        except Exception as describe_error:
                            logger.info(
                                "source_preview_labels_unavailable",
                                source_id=source_id,
                                error_type=type(describe_error).__name__,
                            )
                    describe_by_field = {
                        str(item.get("name")): item for item in describe_records if item.get("name")
                    }
                    semantic_columns = [{
                        "field": field,
                        "data_type": str(describe_by_field.get(field, {}).get("type") or ""),
                        "comment": str(describe_by_field.get(field, {}).get("comment") or ""),
                    } for field in spec.selected_columns]
                    preview_semantics = {}
                    if preview_semantics_enabled and raw_preview_rows:
                        try:
                            (
                                preview_semantics,
                                semantic_response,
                                semantic_prompt,
                                semantic_content,
                            ) = await asyncio.wait_for(
                                asyncio.to_thread(
                                    _infer_preview_semantics,
                                    preview_semantic_client,
                                    preview_semantic_llm["model"],
                                    semantic_columns,
                                    raw_preview_rows,
                                    f"{tenant_id}:{active_db_name}:{physical_name}",
                                ),
                                timeout=min(
                                    preview_semantic_timeout_sec + 1.0,
                                    max(8.0, llm_timeout_sec),
                                ),
                            )
                            if semantic_response is not None:
                                add_token_usage(
                                    request_token_usage,
                                    extract_llm_token_usage(
                                        semantic_response,
                                        semantic_prompt,
                                        semantic_content,
                                        preview_semantic_llm["model"],
                                    ),
                                )
                            if preview_semantics:
                                query_trace.add("source_preview_semantics_ready", {
                                    "source_id": source_id,
                                    "column_count": len(preview_semantics),
                                    "fields": list(preview_semantics),
                                    "model": preview_semantic_llm["model"],
                                })
                                logger.info(
                                    "source_preview_semantics_ready",
                                    source_id=source_id,
                                    model=preview_semantic_llm["model"],
                                    column_count=len(preview_semantics),
                                )
                            elif semantic_response is not None:
                                logger.info(
                                    "source_preview_semantics_skipped",
                                    source_id=source_id,
                                    model=preview_semantic_llm["model"],
                                    reason="no_high_confidence_complete_mapping",
                                )
                        except Exception as semantic_error:
                            # Semantic enrichment is presentation-only. A slow,
                            # unavailable or malformed model response must never
                            # delay or fail the safe source preview itself.
                            logger.info(
                                "source_preview_semantics_unavailable",
                                source_id=source_id,
                                model=preview_semantic_llm.get("model"),
                                error_type=type(semantic_error).__name__,
                            )
                    preview_rows = _apply_preview_semantics(
                        raw_preview_rows, column_labels, preview_semantics
                    ) if preview_semantics else label_source_preview_rows(
                        raw_preview_rows, column_labels
                    )
                    artifact = record_artifact(
                        request.analysis_run_id,
                        tenant_id,
                        username,
                        title=f"{public_source.get('display_name', '关联数据')}预览",
                        data=preview_rows,
                        artifact_type="source_preview",
                        query_sql=spec.sql,
                        source_snapshot={
                            "source_id": source_id,
                            "preview": True,
                            "display_semantics": preview_semantics,
                        },
                    )
                    if artifact:
                        mark_source_preview(
                            request.analysis_run_id,
                            tenant_id,
                            username,
                            source_id,
                            status="ready",
                            artifact_id=artifact["id"],
                            message="关联数据预览已就绪。",
                        )
                    await emit_analysis_event("source_preview_ready", {
                        "source_id": source_id,
                        "preview_status": "ready",
                        "artifact": artifact,
                        # Compatibility mode has no durable artifact.  Keep a
                        # bounded inline preview so it remains usable there.
                        "preview": preview_rows if not artifact else None,
                    })
                    query_trace.add("source_preview_ready", {
                        "source_id": source_id,
                        "row_count": len(preview_rows),
                        "elapsed_ms": _elapsed_ms(preview_start),
                    })
                except Exception as preview_error:
                    elapsed_ms = _elapsed_ms(preview_start)
                    mark_source_preview(
                        request.analysis_run_id,
                        tenant_id,
                        username,
                        source_id,
                        status="failed",
                        message="该来源预览暂不可用，不影响主分析继续执行。",
                    )
                    await emit_analysis_event("source_preview_ready", {
                        "source_id": source_id,
                        "preview_status": "failed",
                        "message": "该来源预览暂不可用，不影响主分析。",
                    })
                    query_trace.add("source_preview_failed", {
                        "source_id": source_id,
                        "reason": type(preview_error).__name__,
                        "error": str(preview_error)[:300],
                        "elapsed_ms": elapsed_ms,
                    })
                    logger.warning(
                        "source_preview_failed",
                        source_id=source_id,
                        source_type=candidate.get("source_type"),
                        dialect=active_db_type,
                        error_type=type(preview_error).__name__,
                        error=str(preview_error)[:500],
                        elapsed_ms=elapsed_ms,
                    )

            async def verify_and_publish_actual_sources(sql_statements: list[str]) -> list[dict]:
                """Replace semantic candidates with the validated SQL table set."""
                if source_selection_task is not None:
                    await asyncio.gather(source_selection_task, return_exceptions=True)

                confirmed_candidates = []
                confirmed_keys = set()
                for statement in sql_statements:
                    if not str(statement or "").strip():
                        continue
                    for candidate in actual_sources_for_sql(
                        all_source_candidates,
                        statement,
                        active_db_type,
                        can_view_physical=can_view_sql_payload,
                    ):
                        source_key = str(candidate.get("source_key") or "").lower().split(".")[-1]
                        if not source_key or source_key in confirmed_keys:
                            continue
                        confirmed_keys.add(source_key)
                        confirmed_candidates.append(candidate)

                for preview_task, _, preview_key in pending_source_previews:
                    normalized_preview_key = str(preview_key or "").lower().split(".")[-1]
                    if normalized_preview_key not in confirmed_keys and not preview_task.done():
                        preview_task.cancel()

                confirmed_public_sources = reconcile_sources(
                    request.analysis_run_id,
                    tenant_id,
                    username,
                    confirmed_candidates,
                )
                await emit_analysis_event("sources_verified", {
                    "sources": confirmed_public_sources,
                    "message": f"已确认 {len(confirmed_public_sources)} 个实际取数来源，未被查询使用的候选来源已移除。",
                })

                previewed_source_keys = source_selection_state.get("previewed_keys") or set()
                normalized_previewed_keys = {
                    str(key or "").lower().split(".")[-1] for key in previewed_source_keys
                }
                for candidate, public_source in zip(confirmed_candidates, confirmed_public_sources):
                    source_key = str(candidate.get("source_key") or "").lower().split(".")[-1]
                    if source_key in normalized_previewed_keys or not can_preview_sources:
                        continue
                    normalized_previewed_keys.add(source_key)
                    task = asyncio.create_task(prepare_source_preview(candidate, public_source))
                    pending_source_previews.append((task, str(public_source.get("id") or ""), source_key))
                source_selection_state["previewed_keys"] = normalized_previewed_keys
                return confirmed_public_sources

            # 来源预览与 PLANNING 状态已由后台任务 _run_source_selection_in_background 负责，
            # 主流程这里不再串行等待来源精选。

            if is_run_interrupted(request.analysis_run_id, tenant_id, username):
                if source_selection_task is not None:
                    source_selection_task.cancel()
                await emit_done(add_total_elapsed({
                    "title": "已中断后续分析",
                    "message": "已按您的要求停止后续查询；当前已完成结果仍会保留。",
                    "data": [],
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "interrupted": True,
                    "analysis_run_id": request.analysis_run_id,
                    "token_usage": {"user": user_bubble_tokens, "ai": 0},
                }))
                return

            if not sql_related_ddl:
                # 无 DDL 时后台来源精选没有意义（候选为空），取消以免残留事件。
                if source_selection_task is not None:
                    source_selection_task.cancel()
                missing_ddl_reason = "missing_ddl" if not related_ddl else "ddl_narrowing_empty"
                missing_ddl_message = (
                    "未召回到可用表结构，已停止生成 SQL，避免猜表或猜字段。"
                    if missing_ddl_reason == "missing_ddl"
                    else "候选表精选后未能组装出对应 DDL，已停止生成 SQL，请根据 RAG 日志检查表名映射。"
                )
                retrieved_context.confidence = estimate_retrieval_confidence(retrieved_context)
                query_trace.add("rag_quality_gate_blocked", {
                    "reason": missing_ddl_reason,
                    "retrieval": retrieved_context.to_trace(),
                })
                await emit_task(
                    "rag_quality_gate_blocked",
                    "error",
                    missing_ddl_message,
                    {"reason": missing_ddl_reason, "retrieval": retrieved_context.to_trace()},
                )
                log_sql_failure_sample(
                    tenant_id=tenant_id,
                    username=username,
                    query=request.query,
                    dialect=active_db_type,
                    error=f"RAG 质量闸门拦截：{missing_ddl_reason}",
                    sql=None,
                    query_trace=query_trace.events,
                    matched_rules=matched_rule_docs,
                    matched_experiences=similar_items,
                )
                await emit_done(add_total_elapsed({
                    "title": "缺少表结构",
                    "message": missing_ddl_message,
                    "sql": None,
                    "data": [],
                    "error": f"RAG 质量闸门拦截：{missing_ddl_reason}",
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "thought_process": "",
                    "token_usage": {"user": user_bubble_tokens, "ai": 0},
                }))
                return
            ddl_reminder = f"\n【当前任务涉及的表结构参考】\n{sql_related_ddl}\n" if sql_related_ddl else ""
            logger.info(
                "rag_prompt_ddl_ready",
                analysis_run_id=request.analysis_run_id,
                tenant_id=tenant_id,
                data_source_id=active_source_id,
                query=actual_search_query,
                prompt_section="当前任务涉及的表结构参考",
                **build_ddl_log_payload(sql_related_ddl),
            )

            # 组装最终 prompt。历史对话已经由 context gate 重写成 standalone question；
            # 正常情况下不再把历史全文重复送给 SQL Generator。仅 resolver fallback 时保留，
            # 作为兼容兜底，避免异常情况下丢失追问语义。
            sql_context_str = context_str if context_resolution.get("fallback") else ""
            previous_sql_section = ""
            if previous_sql_context is not None:
                previous_sql_section = f"""
【上一轮成功查询（追问参考）】
上一轮问题：{previous_sql_context.get('question') or '（未记录）'}
上一轮 SQL：
<previous_sql>
{previous_sql_context.get('sql')}
</previous_sql>

用户本轮追问：{request.query}
请结合上一轮 SQL 理解已有口径和实现，保留未被本轮覆盖的条件，再生成完整的新 SQL；不得未经校验直接执行原 SQL。
"""
            final_query = (
                f"{clarify_instruction}\n"
                f"{ddl_reminder}\n"
                f"{matched_rules_prompt}\n"
                f"{template_guidance}\n"
                f"{sql_context_str}\n"
                f"{previous_sql_section}\n"
                f"基于上述信息，请回答当前最新问题: {actual_search_query}"
            )

            # 保存完整的分角色 prompt 供授权调试用户查看。
            sql_generation_prompt = (
                f"【SYSTEM】\n{SQL_GENERATION_SYSTEM_PROMPT}\n\n【USER】\n{final_query}"
            )

            # ====== 复杂问题多智能体管线 ======
            # 简单问题（_run_simple_fast 已在来源精选处判定）直接走常规 SQL 路径，
            # 避免 planner/decomposer LLM 开销；多步骤模板强制走复杂管线。
            if (
                tenant_settings.get("enable_complex_planner", True)
                and not _run_simple_fast
                and previous_sql_context is None
            ):
                try:
                    from routers.complex_engine import ComplexQueryEngine
                    engine = ComplexQueryEngine(
                        tenant_vn=tenant_vn,
                        llm_client=new_client,
                        llm_model=target_llm["model"],
                        tenant_settings=tenant_settings,
                        dialect=active_db_type,
                        isolation_customer_id=normalized_customer_id,
                        tenant_id=tenant_id,
                        username=username,
                        active_db_name=active_db_name,
                        selected_llm_id=selected_llm_id,
                        sub_task_prompt_base=clarify_instruction,
                        planner_llm_client=planner_client,
                        planner_llm_model=planner_llm["model"],
                        analysis_run_id=request.analysis_run_id,
                        template_definition=template_definition,
                        business_kb_vn=business_kb_vn,
                        preferred_table_names=_selected_source_keys,
                    )
                    def persist_completed_subtask(result: dict):
                        return record_artifact(
                            request.analysis_run_id,
                            tenant_id,
                            username,
                            title=result.get("title") or f"分析结果 {result.get('id', '')}",
                            data=result.get("data") or [],
                            query_sql=result.get("sql"),
                            step_logical_key=f"subtask:{result.get('id')}",
                            artifact_type="derived" if result.get("execution") == "derived" else "table",
                        )
                    complex_start = time.time()
                    complex_result = await asyncio.to_thread(
                        engine.run, actual_search_query, sql_context_str, sql_related_ddl or "",
                        matched_rules_text=matched_rules_prompt + template_guidance,
                        on_progress=emit_threadsafe,
                        on_event=emit_analysis_event_threadsafe,
                        should_stop=lambda: is_run_interrupted(
                            request.analysis_run_id, tenant_id, username
                        ),
                        on_artifact=persist_completed_subtask,
                    )
                    query_trace.add("complex_planner_finished", {
                        "mode": complex_result.get("mode"),
                        "sub_result_count": len(complex_result.get("sub_results") or []),
                        "planner_llm_id": planner_llm.get("id", ""),
                        "planner_llm_model": planner_llm.get("model", ""),
                        "elapsed_ms": _elapsed_ms(complex_start),
                    })

                    if complex_result.get("mode") == "complex":
                        sub_results = complex_result["sub_results"]
                        print(f"[Complex] 管线完成，返回 {len(sub_results)} 个子结果")

                        if complex_result.get("clarification_required"):
                            clarification = (
                                complex_result.get("clarification_message")
                                or "请补充查询所需的业务口径后再继续。"
                            )
                            total_complex_usage = merge_token_usage(
                                request_token_usage,
                                complex_result.get("token_usage") or {},
                                *[(r.token_usage or {}) for r in sub_results],
                            )
                            total_complex_usage["user"] = user_bubble_tokens
                            await emit_done(add_total_elapsed({
                                "mode": "clarify",
                                "title": "需要确认业务口径",
                                "message": clarification,
                                "sql": None,
                                "data": None,
                                "error": None,
                                "chart_suggestion": None,
                                "suggestions": [],
                                "sub_results": [],
                                "clarification_required": True,
                                "context_resolution": {
                                    "action": "clarify",
                                    "clarification": clarification,
                                    "inherited": [],
                                    "overridden": [],
                                    "fallback": False,
                                },
                                "thought_process": "",
                                "real_usage": total_complex_usage.get("prompt", 0),
                                "token_usage": total_complex_usage,
                            }))
                            return

                        confirmed_public_sources = await verify_and_publish_actual_sources(
                            [result.sql for result in sub_results if result.sql]
                        )
                        await emit_agent_trajectory(
                            "核对多维度查询的实际取数来源",
                            f"已从各子任务最终 SQL 中合并去重，确认 {len(confirmed_public_sources)} 个实际取数来源。",
                            "完成态只保留各子任务 SQL 真正引用的表，并自动补建精选集合之外的实际表。",
                            "展示已确认来源和已就绪的查询结果。",
                        )

                        success_count = sum(1 for r in sub_results if not r.error)
                        fail_count = sum(1 for r in sub_results if r.error)
                        msg = f"系统已自动拆解为 {len(sub_results)} 个子查询并分别执行，返回了各维度数据。"
                        if fail_count > 0:
                            msg += f"\n\n> {fail_count} 个子查询执行失败，{success_count} 个成功。点击「AI深度分析」按钮可查看详细分析报告。"

                        # 写入审计日志
                        try:
                            used_tables = []
                            for r in sub_results:
                                if r.sql:
                                    used_tables.extend(extract_sql_table_names(r.sql))
                            log_qa_record(
                                tenant_id=tenant_id, username=username,
                                query=request.query, answer=msg,
                                sql="; ".join([r.sql or "" for r in sub_results if r.sql]),
                                tables=list(set(used_tables)),
                                elapsed_time=round(time.time() - request_start_time, 4),
                                model=target_llm["model"],
                                query_trace=query_trace.events,
                            )
                        except Exception as log_err:
                            print(f"[Complex] 审计日志异常: {log_err}")

                        if fail_count > 0:
                            log_sql_failure_sample(
                                tenant_id=tenant_id,
                                username=username,
                                query=request.query,
                                dialect=active_db_type,
                                error=f"复杂问题子任务失败 {fail_count}/{len(sub_results)}",
                                sql="; ".join([r.sql or "" for r in sub_results if r.sql]),
                                query_trace=query_trace.events,
                                matched_rules=matched_rule_docs,
                                matched_experiences=similar_items,
                            )

                        total_complex_usage = merge_token_usage(
                            request_token_usage,
                            complex_result.get("token_usage") or {},
                            *[(r.token_usage or {}) for r in sub_results],
                        )
                        total_complex_usage["user"] = user_bubble_tokens
                        complex_payload = add_total_elapsed({
                            "mode": "complex",
                            "title": "综合分析结果",
                            "message": msg,
                            "sql": None,
                            "data": None,
                            "chart_suggestion": "text_only",
                            "suggestions": [],
                            "sub_results": [r.model_dump() for r in sub_results],
                            "thought_process": complex_result.get("thought_process", ""),
                            "real_usage": total_complex_usage.get("prompt", 0),
                            "token_usage": total_complex_usage,
                        })
                        # 复杂模式不展示顶层 prompt 和规则（各子任务已独立展示）
                        complex_payload["sql_generation_prompt"] = None
                        complex_payload["matched_rules"] = []
                        await emit_done(complex_payload)
                        return
                except (ExecutionCancelledError, TimeoutError):
                    raise
                except Exception as e:
                    print(f"[Complex] 管线异常，降级到常规模式: {e}")
            # ====== 结束复杂问题管线 ======

            # ====== 缓存与 RAG 准备 ======
            await emit_progress("checking_cache", "正在检查两级缓存（精确 SQL 缓存 → RAG 相似 SQL 经验）与业务规则知识库…")
            cached_sql = None
            cache_start = time.time()

            # 强制刷新模式：只失效请求缓存，不修改知识库训练数据
            if getattr(request, 'force_refresh', False):
                print("[强制刷新] 接收到重试指令，无视内存精确缓存，触发深度思考！")
                invalidate_question_caches(question_cache_key)
                cached_sql = None
            elif context_resolution.get("action") == "follow_up":
                # 追问必须经过携带上一轮 SQL 的生成过程，精确缓存不得绕过上下文。
                cached_sql = None
            else:
                # 一级缓存：精确 SQL 缓存
                cached_sql = get_cached_exact_sql(question_cache_key)
                if cached_sql:
                    print("[缓存命中] 完全相同问题命中 SQL 缓存，跳过大模型生成")
            query_trace.add("exact_sql_cache_checked", {
                "hit": bool(cached_sql),
                "force_refresh": getattr(request, 'force_refresh', False),
                "elapsed_ms": _elapsed_ms(cache_start),
            })
            await emit_task(
                "exact_sql_cache_checked",
                "running",
                (
                    "命中精确 SQL 缓存（同一问题 + 数据源 + 模型），跳过模型生成，直接复用已验证 SQL 进行校验执行。"
                    if cached_sql
                    else (
                        "未命中精确缓存"
                        + ("（命中强制刷新，已忽略缓存）" if getattr(request, 'force_refresh', False) else "")
                        + "，继续召回相似 SQL 经验作为 Few-Shot 参考。"
                    )
                ),
                {"hit": bool(cached_sql), "force_refresh": getattr(request, 'force_refresh', False)},
            )

            # 二级缓存：RAG 相似问题召回，提供 Few-Shot 参考
            similar_sql_hint = ""
            raw_similar_count = 0
            if not cached_sql:
                similar_start = time.time()
                is_force_refresh = getattr(request, 'force_refresh', False)
                similar_items = None if is_force_refresh else get_cached_rag_similar(question_cache_key)

                if similar_items is None:
                    try:
                        similar_items = merge_sql_search_items(
                            retrieve_similar_question_sql(
                                tenant_vn,
                                actual_search_query,
                                max_distance=rag_vector_max_distance,
                                store_scope="local",
                            ),
                            retrieve_similar_question_sql(
                                global_sql_vn,
                                actual_search_query,
                                max_distance=rag_vector_max_distance,
                                store_scope="global",
                                tenant_id=tenant_id,
                                data_source_id=active_source_id,
                                dialect=active_db_type,
                            ),
                        )
                    except Exception:
                        similar_items = []
                    set_cached_rag_similar(question_cache_key, similar_items)
                raw_similar_count = len(similar_items or [])
                similar_items = filter_sql_items_by_applicability(
                    similar_items or [],
                    tenant_id=tenant_id,
                    db_name=active_db_name,
                    dialect=active_db_type,
                    current_schema_fingerprint=current_schema_fingerprint,
                    data_source_id=active_source_id,
                    current_ddl=ddl_corpus,
                )
                similar_items = filter_similar_sql_items(
                    similar_items=similar_items or [],
                    current_ddl=sql_related_ddl or "",
                    dialect=active_db_type,
                    max_items=20,
                )
                similar_items = rerank_sql_items(
                    actual_search_query,
                    similar_items,
                    max_items=3,
                    min_relevance=rag_sql_min_relevance,
                )
                retrieved_context.similar_items = similar_items or []

                if similar_items:
                    similar_sql_hint, _top_item = build_similar_sql_hint(
                        similar_items,
                        actual_search_query,
                        request.query,
                        dialect=active_db_type,
                    )
                    retrieved_context.similar_sql_hint = similar_sql_hint

            retrieved_context.retrieval_quality["similar_sql"] = estimate_similar_sql_quality(
                actual_search_query,
                retrieved_context.similar_items,
            )
            retrieved_context.confidence = estimate_retrieval_confidence(retrieved_context)
            query_trace.add("similar_sql_retrieved", {
                "raw_similar_count": raw_similar_count,
                "similar_count": len(retrieved_context.similar_items),
                "hint_chars": len(similar_sql_hint or ""),
                "confidence": retrieved_context.confidence,
                "quality": retrieved_context.retrieval_quality,
                "missing_slots": retrieved_context.missing_slots,
                "elapsed_ms": _elapsed_ms(similar_start) if not cached_sql else 0,
            })
            _similar_questions = _join_preview(
                [
                    str(item.get("question") or item.get("query") or item.get("sql") or "")[:48]
                    for item in (retrieved_context.similar_items or [])
                ],
                limit=3,
            )
            await emit_task(
                "similar_sql_retrieved",
                "done",
                (
                    f"召回 {raw_similar_count} 条相似 SQL 经验，按当前表结构/方言筛选后保留 {len(retrieved_context.similar_items)} 条"
                    f"{f'：{_similar_questions}' if _similar_questions else ''}，检索置信度 {retrieved_context.confidence:.2f}。"
                ),
                {
                    "raw_similar_count": raw_similar_count,
                    "similar_count": len(retrieved_context.similar_items),
                    "questions": [
                        str(item.get("question") or item.get("query") or "")[:120]
                        for item in (retrieved_context.similar_items or [])
                    ],
                    "confidence": retrieved_context.confidence,
                    "missing_slots": retrieved_context.missing_slots,
                },
            )

            # ====== 调用共享 SQL 生成管线 ======
            await emit_progress(
                "generating_sql",
                f"正在用 {target_llm['model']} 生成并审查 {active_db_type or '数据库'} 方言 SQL，失败时按真实校验报错自动修复重试（最多 3 轮）…",
            )
            _sel_pool = source_selection_state.get("candidates")
            if _sel_pool is None:
                _sel_pool = all_source_candidates
            source_names = [str(item.get("display_name") or item.get("source_key") or "相关来源") for item in _sel_pool[:3]]
            await emit_agent_trajectory(
                "形成可执行的取数方案",
                f"问题要求：{actual_search_query[:120]}；当前优先参考：{'、'.join(source_names) or '已召回的相关来源'}。",
                "先生成只读查询，并在执行前自动补齐租户隔离、行数限制和数据库方言校验；字段映射会在校验通过后确认。",
                "生成候选 SQL 并进行真实数据库校验。",
            )
            pipeline_start = time.time()
            answer_engine = SqlGenerationEngine()
            pipeline_result = await asyncio.to_thread(
                answer_engine.answer,
                question=actual_search_query,
                full_prompt=final_query + similar_sql_hint,
                tenant_vn=tenant_vn,
                llm_client=new_client,
                llm_model=target_llm["model"],
                dialect=active_db_type,
                isolation_customer_id=normalized_customer_id,
                temperature=float(tenant_settings.get("temperature", 0.1)),
                max_rounds=3,
                max_limit=tenant_settings.get("max_limit", 500),
                timeout_sec=float(tenant_settings.get("timeout", 30)),
                enable_isolation_injection=True,
                # 追问不得命中旧答案并跳过上下文生成。
                pre_generated_sql=(
                    None if context_resolution.get("action") == "follow_up" else cached_sql
                ),
                forced_table_candidates=forced_table_candidates if ENABLE_RULE_STRICT_TABLE_CHECK else None,
                forbidden_table_candidates=forbidden_table_candidates if ENABLE_RULE_STRICT_TABLE_CHECK else None,
                # 生成 prompt 用收窄后的表源（full_prompt 里已含 sql_related_ddl），
                # 但隔离注入的"可注入表"必须用全量候选，避免漏掉带 CustomerId 的表。
                ddl=related_ddl,
                matched_rules=prompt_rule_docs,
                enable_llm_review=bool(tenant_settings.get("analysis_llm_sql_review_enabled", False)),
                can_stream_sql_draft=can_view_sql_payload,
                on_progress=emit_threadsafe,
                cancellation_scope=request.analysis_run_id,
                cancellation_probe=lambda: is_run_interrupted(
                    request.analysis_run_id, tenant_id, username
                ),
                system_prompt=SQL_GENERATION_SYSTEM_PROMPT,
            )
            query_trace.add("sql_pipeline_finished", {
                "error": bool(pipeline_result.get("error")),
                "is_pseudo_sql": bool(pipeline_result.get("is_pseudo_sql")),
                "has_sql": bool(pipeline_result.get("sql")),
                "row_count": len(pipeline_result.get("data") or []),
                "retrieval": retrieved_context.to_trace(),
                "elapsed_ms": _elapsed_ms(pipeline_start),
                "timings": pipeline_result.get("timings") or [],
            })
            _pipeline_timings = pipeline_result.get("timings") or []
            _sql_rounds = max(
                (int(t.get("round") or 0) for t in _pipeline_timings if t.get("round")),
                default=1,
            )
            _execute_ms = next(
                (int(t.get("elapsed_ms") or 0) for t in _pipeline_timings
                 if t.get("stage") in {"pipeline.execute_sql", "pipeline.execute_sql_timeout"}),
                None,
            )
            await emit_task(
                "sql_pipeline_finished",
                "error" if pipeline_result.get("error") and not pipeline_result.get("is_pseudo_sql") else "done",
                (
                    f"SQL 管线失败（已尝试 {_sql_rounds} 轮）：{pipeline_result.get('error')}"
                    if pipeline_result.get("error") and not pipeline_result.get("is_pseudo_sql")
                    else (
                        f"SQL 执行完成，返回 {len(pipeline_result.get('data') or [])} 行"
                        + (f"，查询耗时 {_execute_ms}ms。" if _execute_ms is not None else "。")
                        + ("" if _sql_rounds <= 1 else f" 共经 {_sql_rounds} 轮校验。")
                    )
                ),
                {
                    "has_sql": bool(pipeline_result.get("sql")),
                    "row_count": len(pipeline_result.get("data") or []),
                    "is_pseudo_sql": bool(pipeline_result.get("is_pseudo_sql")),
                    "rounds_used": _sql_rounds,
                    "execute_ms": _execute_ms,
                },
            )

            sql_generation_prompt = (
                f"【SYSTEM】\n{SQL_GENERATION_SYSTEM_PROMPT}\n\n"
                f"【USER】\n{final_query}{similar_sql_hint}"
            )

            # ---- 处理 CLARIFY / CHAT 伪 SQL ----
            if pipeline_result["is_pseudo_sql"]:
                pseudo_type = pipeline_result.get("pseudo_type") or "clarify"
                is_clarification = pseudo_type == "clarify"
                clarification = pipeline_result.get("pseudo_message") or "请补充查询所需的业务口径。"
                final_usage = merge_token_usage(request_token_usage, pipeline_result.get("token_usage") or {})
                final_usage["user"] = user_bubble_tokens
                await emit_done(add_total_elapsed({
                    "title": "需要确认业务口径" if is_clarification else "分析说明",
                    "message": clarification,
                    "sql": None,
                    "data": [],
                    "error": None,
                    "chart_suggestion": None,
                    "suggestions": [],
                    "thought_process": pipeline_result["thought_process"],
                    "clarification_required": is_clarification,
                    **({
                        "context_resolution": {
                            "action": "clarify",
                            "clarification": clarification,
                            "inherited": [],
                            "overridden": [],
                            "fallback": False,
                        },
                    } if is_clarification else {}),
                    "real_usage": final_usage.get("prompt", 0),
                    "token_usage": final_usage,
                }))
                return

            # ---- 处理执行错误 ----
            if pipeline_result["error"]:
                fail_msg = pipeline_result["error"]
                final_usage = merge_token_usage(request_token_usage, pipeline_result.get("token_usage") or {})
                final_usage["user"] = user_bubble_tokens
                log_sql_failure_sample(
                    tenant_id=tenant_id,
                    username=username,
                    query=request.query,
                    dialect=active_db_type,
                    error=fail_msg,
                    sql=pipeline_result.get("sql"),
                    query_trace=query_trace.events,
                    matched_rules=matched_rule_docs,
                    matched_experiences=similar_items,
                )
                await emit_done(add_total_elapsed({
                    "title": "SQL任务执行失败",
                    "message": f"系统已按任务链自动重试 3 轮（生成->技术校验->语义审查->执行），仍未成功。最后原因：{fail_msg}",
                    "sql": pipeline_result["sql"],
                    "data": [],
                    "error": fail_msg,
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "thought_process": pipeline_result["thought_process"],
                    "real_usage": final_usage.get("prompt", 0),
                    "token_usage": final_usage,
                }))
                return

            json_data = pipeline_result["data"]
            safe_sql = pipeline_result["sql"]
            thought_process = pipeline_result["thought_process"]
            chart_suggestion = pipeline_result["chart_suggestion"]

            # 来源精选已与 SQL 生成并行完成，此处取回其结果。
            if source_selection_task is not None:
                await asyncio.gather(source_selection_task, return_exceptions=True)
            # 完成态来源以最终通过校验的 SQL 为唯一事实来源。
            # RAG/LLM 精选只负责前期推荐和样本预览；即使 SQL 引用了
            # 精选集合之外的表，也要补建为已确认来源，避免结果完成后来源消失。
            confirmed_public_sources = await verify_and_publish_actual_sources([safe_sql])
            await emit_agent_trajectory(
                "核对候选来源是否实际参与取数",
                f"从最终 SQL 提取实际表名后，确认 {len(confirmed_public_sources)} 个实际取数来源。",
                "最终展示的来源以 SQL 实际引用为准；候选中未使用的来源移除，SQL 新引用的表自动补建。",
                "先向用户交付可查看的查询结果，再决定是否需要补充核验。",
            )

            # Data is real and has completed the full SQL safety/review/execute
            # pipeline at this point.  Send it before the optional presentation
            # LLM call so users can verify the data without waiting for wording.
            await emit_analysis_event("analysis_plan", {
                "mode": "simple",
                "logic_plan": build_business_logic_plan(actual_search_query, safe_sql, active_db_type),
            })
            ready_artifact = record_artifact(
                request.analysis_run_id,
                tenant_id,
                username,
                title="查询结果",
                data=json_data,
                query_sql=safe_sql,
                step_logical_key="simple:query",
                is_truncated=bool(len(json_data or []) >= tenant_settings.get("max_limit", 500)),
            )
            await emit_analysis_event("data_ready", {
                "mode": "simple",
                "title": "查询结果",
                # Once an artifact exists the SSE only carries a bounded preview;
                # the stable card hydrates rows from /api/artifacts/{id}/rows.
                "data": json_data if not ready_artifact else None,
                "data_preview": json_data[:20],
                "row_count": len(json_data),
                "chart_suggestion": chart_suggestion,
                "logic_plan": build_business_logic_plan(actual_search_query, safe_sql, active_db_type),
                "verification": build_result_verification(
                    json_data, safe_sql, tenant_settings.get("max_limit", 500)
                ),
                "evidence_summary": build_evidence_summary(
                    row_count=len(json_data),
                    is_truncated=bool(len(json_data or []) >= tenant_settings.get("max_limit", 500)),
                    elapsed_time=(_execute_ms or 0) / 1000,
                    sources=[
                        str(s.get("display_name") or s.get("source_key"))
                        for s in confirmed_public_sources
                    ],
                ),
                "artifact_ref": ready_artifact,
            })
            await emit_agent_trajectory(
                "判断首批结果是否足以回答问题",
                f"主查询已返回 {len(json_data)} 行，并已生成可追溯的数据结果。",
                "根据结果规模、字段画像和问题意图判断是否需要额外的统计或异常核验。",
                "生成结论；如发现信息不足则执行一项有明确目的的补充分析。",
            )

            if (
                tenant_settings.get("analysis_adaptive_followup_enabled", True)
                and not is_run_interrupted(request.analysis_run_id, tenant_id, username)
                and ready_artifact
            ):
                decision = plan_followup(
                    actual_search_query,
                    json_data,
                    ready_artifact.get("profile", {}).get("fields", []),
                    ready_artifact.get("profile", {}),
                    has_replayable_query=bool(safe_sql),
                )
                await emit_analysis_event("analysis_decision", {
                    "decision": decision,
                    "message": (
                        decision.get("reason")
                        if decision.get("action") == "stop"
                        else f"首批数据已就绪。{decision.get('reason')}，系统将自动补充一步。"
                    ),
                })
                await emit_agent_trajectory(
                    "决定是否追加分析步骤",
                    decision.get("reason") or "已评估首批结果的完整性与可解释性。",
                    "停止补充分析。" if decision.get("action") == "stop" else f"执行补充步骤：{decision.get('title') or '补充分析'}。",
                    "生成面向用户的结果解读。" if decision.get("action") == "stop" else "执行补充查询或对已返回数据进行派生核验。",
                )
                if decision.get("action") != "stop" and int(decision.get("max_steps") or 0) > 0:
                    persist_adaptive_step(
                        request.analysis_run_id, tenant_id, username,
                        decision, status="RUNNING",
                    )
                    _followup_reason = decision.get("reason")
                    await emit_progress(
                        "adaptive_followup",
                        f"正在执行补充步骤：{decision.get('title') or '补充分析'}。"
                        + (f"依据：{_followup_reason}" if _followup_reason else ""),
                    )
                    followup_sql = None
                    try:
                        if decision.get("action") == "count_full_result":
                            followup_sql = build_full_count_query(safe_sql, active_db_type)
                            followup_df = await asyncio.to_thread(
                                execute_sql_with_timeout,
                                tenant_vn,
                                followup_sql,
                                min(float(tenant_settings.get("timeout", 30)), 20.0),
                                SQL_EXECUTOR,
                                request.analysis_run_id,
                                lambda: is_run_interrupted(request.analysis_run_id, tenant_id, username),
                            )
                            followup_rows = dataframe_to_json_records(followup_df)
                        else:
                            followup_rows = execute_derived_followup(
                                decision, json_data, ready_artifact.get("profile", {})
                            )
                        followup_artifact = record_artifact(
                            request.analysis_run_id,
                            tenant_id,
                            username,
                            title=decision.get("title") or "补充分析",
                            data=followup_rows,
                            query_sql=followup_sql,
                            step_logical_key="adaptive:1",
                            artifact_type="derived",
                            source_snapshot={
                                "adaptive": True,
                                "decision": decision,
                                "upstream_artifact_id": ready_artifact.get("id"),
                            },
                        )
                        persist_adaptive_step(
                            request.analysis_run_id, tenant_id, username,
                            decision, status="COMPLETED", data_preview=followup_rows,
                        )
                        if followup_artifact:
                            adaptive_result = {
                                "id": "adaptive-1",
                                "title": decision.get("title") or "补充分析",
                                "reason": decision.get("reason"),
                                "data": followup_rows,
                                "artifact_ref": followup_artifact,
                            }
                            adaptive_results.append(adaptive_result)
                            await emit_analysis_event("adaptive_result", {
                                **adaptive_result,
                                "data": None,
                                "data_preview": followup_rows[:20],
                                "row_count": len(followup_rows),
                            })
                    except Exception:
                        persist_adaptive_step(
                            request.analysis_run_id, tenant_id, username,
                            decision, status="FAILED",
                            safe_error_message="补充分析未完成，首批结果不受影响。",
                        )
                        await emit_analysis_event("adaptive_result", {
                            "id": "adaptive-1",
                            "title": decision.get("title") or "补充分析",
                            "status": "failed",
                            "message": "补充分析未完成，首批结果不受影响，系统将继续生成基础报告。",
                        })

            # 缓存命中的思考文案兜底
            if cached_sql and not thought_process:
                thought_process = "系统已完美理解您的意图，并直接从极速缓存中提取了经过验证的标准逻辑，无需重新推理。"

            # 缓存成功执行的 SQL
            set_cached_exact_sql(question_cache_key, safe_sql, source="pipeline")

        finally:
            pass

        # ---- AI 总结与图表建议 ----
        message = f"为您找到 {len(json_data)} 条数据分析结果："
        suggestions = []
        title = "数据洞察"
        actual_model = target_llm["model"]
        real_prompt_tokens = 0
        formatting_token_usage = new_token_usage()

        formatting_start = time.time()
        formatting_skipped = not json_data
        if formatting_skipped:
            empty_presentation = build_empty_result_presentation()
            title = empty_presentation["title"]
            message = empty_presentation["message"]
            chart_suggestion = empty_presentation["chart_suggestion"]
            suggestions = empty_presentation["suggestions"]
        else:
            try:
                sample_keys = list(json_data[0].keys())
                has_numeric = False
                for k, v in json_data[0].items():
                    if isinstance(v, (int, float)) or (isinstance(v, str) and v.replace('.', '', 1).isdigit()):
                        has_numeric = True
                        break

                current_limit = tenant_settings.get("max_limit", 500)
                is_truncated = len(json_data) >= current_limit

                count_info = f"共 {len(json_data)} 条"
                if is_truncated:
                    count_info += f"（警报：由于全局安全阈值，底层数据已被强制截断为 {current_limit} 条。这并非真实的数据库全量！）"

                await emit_progress(
                    "formatting",
                    f"正在基于 {len(json_data or [])} 行样本与 {len(sample_keys) if isinstance(sample_keys, (list, set, tuple)) else 0} 个字段生成自然语言总结与可视化建议…",
                )

                # 让 LLM 根据数据样本和统计特征生成自然语言总结和可视化建议
                llm_prompt = f"""
                用户原始问题：{request.query}
                本次实际执行的完整查询意图：{actual_search_query}
                SQL执行结果：{count_info}
                数据包含的列名：{sample_keys}
                【系统物理判定：该数据是否包含数值型指标？】：{'是' if has_numeric else '否'}
                前3条数据样本：{json_data[:3]}

                请严格按JSON格式输出以下字段：
                {{
                    "title": "概括性标题(限10字内)",
                    "message": "一句话回答用户。如果系统提示了数据被截断，你【必须】在回复中明确说明'受单次查询最大返回行数限制，仅为您展示前 {current_limit} 条记录'，绝不能误导用户这是真实全量！",
                    "chart": "建议的渲染模式",
                    "suggestions": ["追问1", "追问2"]
                }}

                【chart字段红线规则】：
                1. 仅限可选值：table, bar, line, pie
                2. 【一票否决】：如果【系统物理判定】为"否"，【强制】输出 table，禁止画图！
                3. 【一票否决】：如果用户明确是在查"明细"、"名单"或数据只有 1 条，【强制】输出 table！
                4. 【建议画图】：如果【系统物理判定】为"是"，且含有分类维度，请务必选择 bar, line 或 pie！
                """

                response = await asyncio.to_thread(
                    new_client.chat.completions.create,
                    model=target_llm["model"],
                    messages=[{"role": "user", "content": llm_prompt}],
                    temperature=tenant_settings.get("temperature", 0.1),
                )

                formatting_token_usage = extract_llm_token_usage(
                    response,
                    llm_prompt,
                    response.choices[0].message.content or "",
                    target_llm["model"],
                )
                real_prompt_tokens = formatting_token_usage.get("prompt", 0)
                print(f"[Token 探针] 本次发送上下文真实消耗: {real_prompt_tokens} Tokens")

                json_str = re.search(r'\{.*\}', response.choices[0].message.content, re.DOTALL)
                if json_str:
                    res_dict = json.loads(json_str.group())
                    message = res_dict.get("message", message)
                    suggestions = res_dict.get("suggestions", [])
                    title = res_dict.get("title", title)
                    parsed_chart = res_dict.get("chart", "table").lower()
                    chart_suggestion = parsed_chart if parsed_chart in ['bar', 'line', 'pie', 'table'] else 'table'

            except Exception as e:
                print("AI生成总结和图表建议失败:", str(e))

        query_trace.add("formatting_finished", {
            "elapsed_ms": _elapsed_ms(formatting_start),
            "row_count": len(json_data or []),
            "chart_suggestion": chart_suggestion,
            "suggestion_count": len(suggestions or []),
            "skipped": formatting_skipped,
            "skip_reason": "empty_result" if formatting_skipped else "",
        })

        _fmt_rows = len(json_data or [])
        _fmt_cols = len(json_data[0].keys()) if json_data and isinstance(json_data[0], dict) else 0
        await emit_task(
            "formatting",
            "done",
            f"结果已就绪：{_fmt_rows} 行 × {_fmt_cols} 列。",
            {
                "chart_suggestion": chart_suggestion,
                "suggestion_count": len(suggestions),
                "row_count": _fmt_rows,
                "column_count": _fmt_cols,
                "skipped": formatting_skipped,
            },
        )

        # ---- 审计日志记录 ----
        try:
            used_tables = list(extract_sql_table_names(safe_sql)) if safe_sql else []
            final_elapsed = round(time.time() - request_start_time, 4)
            log_qa_record(
                tenant_id=tenant_id,
                username=username,
                query=request.query,
                answer=message,
                sql=safe_sql,
                tables=used_tables,
                elapsed_time=final_elapsed,
                model=actual_model,
                query_trace=query_trace.events,
            )
        except Exception as log_err:
            print(f"日志记录流程异常: {log_err}")

        # ---- 发送最终结果 ----
        final_token_usage = merge_token_usage(
            request_token_usage,
            pipeline_result.get("token_usage") if "pipeline_result" in locals() else {},
            formatting_token_usage,
        )
        final_token_usage["user"] = user_bubble_tokens
        await emit_done(add_total_elapsed({
            "title": title,
            "message": message,
            "sql": safe_sql,
            # Avoid sending the same durable result a second time. Compatibility
            # mode (without an analysis run/artifact) still receives inline rows.
            "data": json_data if not ready_artifact else None,
            "data_preview": json_data[:20],
            "chart_suggestion": chart_suggestion,
            "suggestions": suggestions,
            "actual_model": actual_model,
            "real_usage": final_token_usage.get("prompt", 0),
            "thought_process": thought_process,
            "standalone_question": actual_search_query,
            "query_summary": build_business_logic_plan(
                actual_search_query, safe_sql, active_db_type
            ).get("summary", ""),
            "context_resolution": context_resolution_public,
            "logic_plan": build_business_logic_plan(actual_search_query, safe_sql, active_db_type),
            "verification": build_result_verification(
                json_data, safe_sql, tenant_settings.get("max_limit", 500)
            ),
            "evidence_summary": build_evidence_summary(
                row_count=len(json_data),
                is_truncated=bool(len(json_data or []) >= tenant_settings.get("max_limit", 500)),
                elapsed_time=(_execute_ms or 0) / 1000,
                sources=[
                    str(s.get("display_name") or s.get("source_key"))
                    for s in confirmed_public_sources
                ],
            ),
            "adaptive_results": [{
                **item,
                "data": None,
                "data_preview": (item.get("data") or [])[:20],
            } if item.get("artifact_ref") else item for item in adaptive_results],
            "artifact_refs": [
                ready_artifact,
                *[item.get("artifact_ref") for item in adaptive_results if item.get("artifact_ref")],
            ] if ready_artifact else [],
            "token_usage": final_token_usage
        }))
        complete_run(
            request.analysis_run_id,
            tenant_id,
            username,
            "分析完成，数据结果与报告均已就绪。",
        )
        return

    async def _run():
        try:
            await _run_impl()
        except Exception as e:
            try:
                log_sql_failure_sample(
                    tenant_id=current_user.get("tenant_id", ""),
                    username=current_user.get("username", ""),
                    query=request.query,
                    dialect=app_state.active_db_types.get(current_user.get("tenant_id", ""), ""),
                    error=f"未捕获异常: {str(e)}",
                    sql=None,
                    query_trace=query_trace.events if 'query_trace' in locals() else [],
                )
            except Exception as log_err:
                print(f"[失败样本] 外层异常记录失败: {log_err}")
            mark_run_status(
                request.analysis_run_id,
                tenant_id,
                username,
                "FAILED",
                "分析执行失败，已保留完成的中间结果，可从失败步骤重试。",
            )
            await emit_error(f"查询失败: {str(e)}")
        finally:
            if request.analysis_run_id:
                lease_db = SessionLocal()
                try:
                    release_run_lease(lease_db, request.analysis_run_id, lease_owner)
                finally:
                    lease_db.close()

    # 在事件循环中创建后台任务执行主逻辑
    asyncio.create_task(_run())

    # ---- SSE 流式响应生成器 ----
    async def _stream():
        event_seq = 0
        while True:
            legacy_event = await queue.get()
            event_seq += 1
            event = normalize_legacy_event(
                legacy_event, seq=event_seq, run_id=request.analysis_run_id
            )
            yield event.encode_sse()
            if event.kind == "terminal":
                break

    return StreamingResponse(_stream(), media_type="text/event-stream")


    # =====================================================================
    # 直接 SQL 执行端点
    # =====================================================================
