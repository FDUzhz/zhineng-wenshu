"""问答 HTTP 路由与兼容导出。

问答编排位于 ``services.chat_workflow``，SQL 型回答引擎位于
``services.sql_generation``，缓存和审计等共享能力位于
``services.chat_support``。本模块保留 API 路由及历史 helper 的兼容导出。
"""

import re, json, random, os, asyncio, uuid
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
import concurrent.futures
import time
from threading import Lock
from openai import AsyncOpenAI, OpenAI
import tiktoken

from schemas.payloads import AskRequest, RunSQLRequest, AnalyzeRequest, RefreshSuggestionsRequest, ExtractRuleRequest, AnswerFeedbackRequest
from core.state import app_state
from core.config import DATA_DIR, get_default_tenant_settings, get_effective_tenant_settings, get_platform_settings
from core.logging import get_logger
from core.security import get_current_user
from core.tenant_isolation import resolve_tenant_customer_id
from services.context_gate import compact_history_for_context_gate, resolve_conversational_query
from services.analysis_formatter import build_analysis_prompt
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
    enrich_source_candidates,
    select_relevant_sources,
    select_relevant_sources_fast,
    sources_for_sql,
)
from services.analysis.adaptive_loop import build_full_count_query, execute_derived_followup, plan_followup
from services.analysis.evidence import resolve_numeric_evidence
from services.analysis.report_verifier import build_four_layer_verification
from services.analysis.lease import release_run_lease, renew_run_lease, try_acquire_run_lease
from services.analysis.telemetry import increment, observe
from services.query_context import QueryContext, QueryTrace, RetrievedContext
from services.sql_execution import ExecutionCancelledError, execute_sql_with_timeout
from services.rag_retriever import (
    _filter_rule_docs_by_scope,
    _load_ddl_docs_from_training_data,
    _load_keyword_docs_from_training_data,
    build_matched_rules_prompt,
    build_similar_sql_hint,
    collect_tables_from_sql_examples,
    estimate_ddl_retrieval_quality,
    estimate_retrieval_confidence,
    estimate_rule_retrieval_quality,
    estimate_similar_sql_quality,
    extract_table_names_from_ddl,
    filter_sql_items_by_relevance,
    filter_similar_sql_items,
    hybrid_retrieve_ddl,
    hybrid_retrieve_rule_docs,
)

from core.db import SessionLocal, get_db
from core.models import AnalysisTemplateVersion, InsightReport, ResultArtifact, Tenant
from repositories.analysis import append_event, get_owned_run, new_id


def _tenant_effective_settings(db: Session, tenant: Tenant | None) -> dict:
    return get_effective_tenant_settings(tenant.settings if tenant else None, get_platform_settings(db))

import sqlglot
from sqlglot import exp

# =====================================================================
# 审计日志引擎 (Audit Logger)
# =====================================================================
# 使用独立的 SQLite 文件存储所有问答记录，支持后续分析和反馈追踪

import sqlite3
import datetime

from services.chat_support import (
    FEEDBACK_FILE,
    QA_LOG_DB,
    SQL_FAILURE_LOG_FILE,
    SOURCE_PREVIEW_EXECUTOR,
    SOURCE_PREVIEW_MAX_WORKERS,
    _brief_rule_name,
    _get_source_error_message,
    _join_preview,
    _mask_source_for_trace,
    _prune_expired_cache,
    _resolve_saved_data_source,
    _saved_data_source_candidates,
    build_feedback_instruction,
    build_positive_feedback_memory,
    build_question_cache_key,
    feedback_lock,
    get_cached_exact_sql,
    get_cached_rag_similar,
    init_audit_db,
    invalidate_question_caches,
    is_same_answer_feedback,
    load_feedback_records,
    log_qa_record,
    log_sql_failure_sample,
    extract_positive_feedback_knowledge,
    normalize_question_text,
    save_feedback_records,
    set_cached_exact_sql,
    set_cached_rag_similar,
    update_qa_feedback_log,
)
from services.streaming import StreamEvent

# Backward-compatible re-exports for existing callers and tests. New business
# code must import these capabilities from services.sql_generation directly.
from services.sql_generation import (
    ENABLE_RULE_STRICT_TABLE_CHECK,
    SQL_EXECUTOR,
    _elapsed_ms,
    _filter_ddl_to_tables,
    add_token_usage,
    auto_inject_tenant_isolation,
    build_business_logic_plan,
    build_empty_result_presentation,
    build_evidence_summary,
    build_result_verification,
    dataframe_to_json_records,
    enforce_sql_limit,
    extract_forced_table_candidates,
    extract_llm_token_usage,
    extract_rule_referenced_tables,
    extract_rule_table_constraints,
    extract_sql_table_names,
    extract_tables_with_column_from_ddl,
    fix_clickhouse_sql,
    get_token_count,
    merge_token_usage,
    new_token_usage,
    repair_sql_with_validation_error,
    review_sql_syntax_with_llm,
    run_sql_generation_pipeline,
    strip_sql_fence,
    validate_final_sql_before_execution,
)


def create_chat_completion_with_wall_timeout(client, request_kwargs: dict, timeout_sec: float | None):
    """Compatibility bridge for callers that historically patched this module."""
    from services import sql_generation

    original_async_client = sql_generation.AsyncOpenAI
    sql_generation.AsyncOpenAI = AsyncOpenAI
    try:
        return sql_generation.create_chat_completion_with_wall_timeout(
            client, request_kwargs, timeout_sec
        )
    finally:
        sql_generation.AsyncOpenAI = original_async_client

router = APIRouter()
report_logger = get_logger(component="report_generation")


def _bounded_number(value, default, minimum, maximum, cast):
    try:
        parsed = cast(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


@router.post("/api/ask")
async def ask_database(request: AskRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Start the answer workflow; HTTP routing remains intentionally thin."""
    from services.chat_workflow import run_ask_workflow
    return await run_ask_workflow(request, current_user, db)

@router.post("/api/run_sql")
def run_sql_direct(request: RunSQLRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    直接执行用户提供的 SQL 语句。

    安全防护（多层）：
    1. 安全检查：is_sql_safe 黑名单拦截危险关键字
    2. AST 隔离注入：自动补齐缺失的 CustomerId 过滤条件
    3. 物理拦截：AST 修复失败时拒绝执行并返回安全警告

    仅允许 SELECT 类只读操作，任何写操作均被拦截。
    """
    tenant_id = current_user["tenant_id"]
    try:
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        tenant_vn = app_state.get_vn(tenant_id)
        clean_sql = strip_sql_fence(request.sql)

        # 注入隔离条件
        normalized_customer_id = resolve_tenant_customer_id(tenant)
        if normalized_customer_id:
            tenant_vn.config['isolation_customer_id'] = normalized_customer_id
            tenant_vn.isolation_customer_id = normalized_customer_id
            tenant_vn.config['isolation_field_name'] = 'CustomerId'
            tenant_vn.isolation_field_name = 'CustomerId'

        if not tenant_vn.is_sql_safe(request.sql):
            raise HTTPException(status_code=400, detail="禁止执行包含修改或删除指令的 SQL。")

        # =====================================================================
        # 物理拦截网关：检查并补全租户隔离条件
        # =====================================================================
        if normalized_customer_id:
            # 1. 检查 SQL 中是否已包含隔离条件（子串匹配）
            is_safe = str(normalized_customer_id) in clean_sql

            # 2. 如果不安全，启动 AST 自动修复
            if not is_safe:
                print(f"[兜底修复] 发现 AI 漏写隔离条件，正在尝试使用 AST 自动补齐...")
                current_dialect = getattr(tenant_vn, "dialect", "mysql")
                fixed_sql = auto_inject_tenant_isolation(
                    clean_sql,
                    str(normalized_customer_id),
                    dialect=current_dialect,
                )

                # 验证修复结果是否有效且安全
                if fixed_sql and str(normalized_customer_id) in fixed_sql:
                    print(f"[修复成功] 原始SQL: {clean_sql}")
                    print(f"[修复成功] 修正SQL: {fixed_sql}")
                    clean_sql = fixed_sql  # 用修复后的安全 SQL 替换
                else:
                    # 3. AST 修复失败：执行绝对物理掐断
                    print(f"[严重安全警报] 越权查询拦截！AI 漏写了隔离条件，且 AST 自动修复失败。")
                    print(f"期望条件包含: CustomerId = '{normalized_customer_id}'")
                    print(f"生成的 SQL: {clean_sql}")
                    return {
                        "title": "数据安全拦截",
                        "message": f"系统检测到本次查询未包含必要的数据隔离条件（CustomerId = '{normalized_customer_id}'），且自动修复失败。为保护数据安全，后端已物理拦截本次查询！\n\n**建议：**\n系统为了防止跨企业数据泄露，严格要求查询主表时必须包含租户识别码。请尝试重新提问。",
                        "sql": clean_sql,
                        "data": [],
                    }

        current_dialect = getattr(tenant_vn, "dialect", "mysql")
        if (current_dialect or "").lower() == "clickhouse":
            clean_sql = fix_clickhouse_sql(clean_sql)

        valid, validation_reason = validate_final_sql_before_execution(
            tenant_vn=tenant_vn,
            sql=clean_sql,
            dialect=current_dialect,
            timeout_sec=10,
        )
        if not valid:
            raise HTTPException(status_code=400, detail=validation_reason)

        # 执行 SQL（经过安全审查的 clean_sql）
        df = execute_sql_with_timeout(
            tenant_vn,
            clean_sql,
            30,
            SQL_EXECUTOR,
        )
        json_data = dataframe_to_json_records(df)
        return {"data": json_data, "sql": clean_sql}
    except concurrent.futures.TimeoutError:
        raise HTTPException(status_code=504, detail="SQL执行超时，请缩小查询范围或增加过滤条件。")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SQL执行异常: {str(e)}")


# =====================================================================
# 辅助端点：数据分析 / 建议刷新 / 规则提取 / 反馈
# =====================================================================


def _prepare_analysis_context(request: AnalyzeRequest, current_user: dict, db: Session):
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    tenant_settings = _tenant_effective_settings(db, tenant)
    if request.automatic and not tenant_settings.get("analysis_auto_report_enabled", True):
        raise HTTPException(status_code=409, detail="自动综合报告尚未对当前租户开启")
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
    if not target_llm:
        raise HTTPException(status_code=400, detail="未配置可用大模型")
    report_timeout_sec = _bounded_number(
        tenant_settings.get("analysis_report_timeout_sec"), 45.0, 10.0, 120.0, float
    )
    max_tokens_key = (
        "analysis_auto_report_max_tokens"
        if request.automatic
        else "analysis_manual_report_max_tokens"
    )
    default_max_tokens = 900 if request.automatic else 1800
    report_max_tokens = _bounded_number(
        tenant_settings.get(max_tokens_key), default_max_tokens, 300, 4000, int
    )
    client = OpenAI(
        api_key=target_llm["api_key"],
        base_url=target_llm["base_url"],
        timeout=report_timeout_sec,
        max_retries=0,
    )

    username = str(current_user.get("username") or current_user.get("sub") or "")
    owned_run = None
    owned_artifacts = []
    if request.analysis_run_id:
        owned_run = get_owned_run(db, request.analysis_run_id, tenant_id, username)
        if not owned_run:
            raise HTTPException(status_code=404, detail="分析任务不存在或无权访问")
        if request.artifact_ids:
            owned_artifacts = db.query(ResultArtifact).filter(
                ResultArtifact.run_id == owned_run.id,
                ResultArtifact.tenant_id == tenant_id,
                ResultArtifact.username == username,
                ResultArtifact.id.in_(request.artifact_ids[:20]),
            ).all()
            artifact_by_id = {artifact.id: artifact for artifact in owned_artifacts}
            owned_artifacts = [artifact_by_id[item] for item in request.artifact_ids if item in artifact_by_id]
            if len(owned_artifacts) != len(set(request.artifact_ids)):
                raise HTTPException(status_code=400, detail="部分数据结果不存在或不属于当前分析")

    analysis_data = request.data
    analysis_sub_results = request.sub_results
    if owned_artifacts:
        if len(owned_artifacts) == 1 and not request.sub_results:
            analysis_data = owned_artifacts[0].data_json or []
            analysis_sub_results = []
        else:
            analysis_data = []
            analysis_sub_results = [{
                "id": index + 1,
                "title": (artifact.source_snapshot or {}).get("title") or f"数据结果 {index + 1}",
                "data": artifact.data_json or [],
            } for index, artifact in enumerate(owned_artifacts)]
    if not analysis_data and not analysis_sub_results:
        raise HTTPException(status_code=400, detail="没有可供分析的数据结果")
    prompt, input_summary = build_analysis_prompt(
        request.query,
        analysis_data,
        analysis_sub_results,
        compact=bool(request.automatic),
    )
    generation_options = {
        "timeout_sec": report_timeout_sec,
        "max_tokens": report_max_tokens,
    }
    return (
        client,
        target_llm,
        owned_run,
        owned_artifacts,
        prompt,
        input_summary,
        generation_options,
    )


def _persist_analysis_report(
    db: Session,
    owned_run,
    owned_artifacts: list,
    analysis: str,
    input_summary: dict,
    model: str,
    automatic: bool,
):
    if not owned_run:
        return None
    previous = db.query(InsightReport).filter(InsightReport.run_id == owned_run.id).order_by(
        InsightReport.version.desc()
    ).first()
    version = int(previous.version if previous else 0) + 1
    sections = []
    active_title = "分析报告"
    active_lines = []
    for line in analysis.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if active_lines:
                sections.append({"title": active_title, "content": "\n".join(active_lines).strip()})
            active_title = stripped.lstrip("#").strip() or "分析报告"
            active_lines = []
        else:
            active_lines.append(line)
    if active_lines or not sections:
        sections.append({"title": active_title, "content": "\n".join(active_lines).strip()})
    summary_section = next((item for item in sections if "核心结论" in item["title"]), sections[0])
    claims = []
    for line in analysis.splitlines():
        claim_text = line.strip().lstrip("-* ")
        if not claim_text or not re.search(r"\d", claim_text):
            continue
        ref_numbers = [int(value) for value in re.findall(r"\[结果(\d+)\]", claim_text)]
        artifact_refs = [
            owned_artifacts[index - 1].id
            for index in ref_numbers
            if 1 <= index <= len(owned_artifacts)
        ]
        claim_artifacts = [
            owned_artifacts[index - 1]
            for index in ref_numbers
            if 1 <= index <= len(owned_artifacts)
        ]
        evidence = resolve_numeric_evidence(claim_text, claim_artifacts)
        if re.search(r"建议|应当|需要", claim_text):
            claim_type = "recommendation"
        elif re.search(r"可能|推测|原因", claim_text):
            claim_type = "hypothesis"
        elif re.search(r"趋势|上升|下降|增长|下滑", claim_text):
            claim_type = "trend"
        elif re.search(r"同比|环比|较|高于|低于", claim_text):
            claim_type = "comparison"
        else:
            claim_type = "fact"
        verified = bool(artifact_refs and evidence)
        claims.append({
            "id": f"claim_{len(claims) + 1:02d}",
            "type": claim_type,
            "text": claim_text[:1000],
            "artifact_ids": artifact_refs,
            "evidence": evidence,
            "citation_verified": bool(artifact_refs),
            "verified": verified,
            "confidence": 1.0 if verified else (0.65 if artifact_refs else 0.35),
        })
    verification = build_four_layer_verification(owned_artifacts, claims, input_summary)
    report = InsightReport(
        id=new_id("report"), run_id=owned_run.id, version=version,
        status="completed", title="Agent 综合分析报告",
        summary=summary_section.get("content") or analysis[:500], sections=sections,
        result_blocks=[{
            "artifact_id": artifact.id,
            "title": (artifact.source_snapshot or {}).get("title") or f"数据结果 {index + 1}",
            "version": artifact.version, "row_count": artifact.row_count,
        } for index, artifact in enumerate(owned_artifacts)],
        claims=claims, artifact_ids=[artifact.id for artifact in owned_artifacts],
        verification=verification,
        model_snapshot={"model": model, "automatic": automatic},
    )
    db.add(report)
    db.flush()
    owned_run.report_completed_at = datetime.datetime.utcnow()
    if owned_run.first_artifact_at:
        observe(
            "analysis_report_duration_seconds",
            (owned_run.report_completed_at - owned_run.first_artifact_at).total_seconds(),
        )
    increment("analysis_reports_completed_total")
    append_event(db, owned_run, "report.ready", {
        "report_id": report.id, "version": report.version,
        "artifact_ids": report.artifact_ids,
        "message": "Agent 已综合全部可用结果，分析报告已就绪。",
    }, entity_type="report", entity_id=report.id)
    db.commit()
    return report


@router.post("/api/analyze")
async def analyze_data(request: AnalyzeRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    对已有数据执行 AI 深度分析。

    与 ask 端点的区别：不生成 SQL，直接使用已有数据进行自然语言分析。
    """
    (
        client,
        target_llm,
        owned_run,
        owned_artifacts,
        prompt,
        input_summary,
        generation_options,
    ) = _prepare_analysis_context(request, current_user, db)
    generation_started = time.monotonic()
    resp = await asyncio.to_thread(
        client.chat.completions.create,
        model=target_llm["model"],
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2 if request.automatic else 0.3,
        max_tokens=generation_options["max_tokens"],
    )
    analysis = (resp.choices[0].message.content or "").strip()
    report_logger.info(
        "analysis_report_generated",
        run_id=request.analysis_run_id,
        model=target_llm["model"],
        automatic=bool(request.automatic),
        elapsed_ms=round((time.monotonic() - generation_started) * 1000),
        prompt_chars=len(prompt),
        response_chars=len(analysis),
        max_tokens=generation_options["max_tokens"],
    )
    token_usage = extract_llm_token_usage(resp, prompt, analysis, target_llm["model"])
    report = _persist_analysis_report(
        db, owned_run, owned_artifacts, analysis, input_summary,
        target_llm["model"], request.automatic,
    )
    report_id = report.id if report else None
    # Keep aliases during the compatibility window. New clients should use
    # `analysis`; legacy clients previously looked for `insight` or `message`.
    return {
        "analysis": analysis,
        "insight": analysis,
        "message": analysis,
        "token_usage": token_usage,
        "actual_model": target_llm["model"],
        "report_id": report_id,
        "report_verification": report.verification if report else None,
        "report_claims": report.claims if report else [],
        "input_summary": {
            "simple_row_count": input_summary["simple"]["row_count"],
            "sub_result_count": len(input_summary["sub_results"]),
            "omitted_sub_result_count": input_summary["omitted_sub_result_count"],
        },
    }


@router.post("/api/analyze/stream")
async def analyze_data_stream(
    request: AnalyzeRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Stream report deltas while preserving the same grounded final report contract."""
    (
        _client,
        target_llm,
        owned_run,
        owned_artifacts,
        prompt,
        input_summary,
        generation_options,
    ) = _prepare_analysis_context(request, current_user, db)
    delta_queue: asyncio.Queue = asyncio.Queue()

    async def produce_deltas():
        try:
            async with AsyncOpenAI(
                api_key=target_llm["api_key"],
                base_url=target_llm["base_url"],
                timeout=generation_options["timeout_sec"],
                max_retries=0,
            ) as async_client:
                response_stream = await async_client.chat.completions.create(
                    model=target_llm["model"],
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2 if request.automatic else 0.3,
                    max_tokens=generation_options["max_tokens"],
                    stream=True,
                )
                async for chunk in response_stream:
                    choices = getattr(chunk, "choices", None) or []
                    delta = getattr(choices[0].delta, "content", None) if choices else None
                    if delta:
                        delta_queue.put_nowait(("delta", delta))
            delta_queue.put_nowait(("done", None))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            report_logger.warning(
                "analysis_report_generation_failed",
                run_id=request.analysis_run_id,
                model=target_llm["model"],
                error_type=type(exc).__name__,
                error=str(exc)[:500],
            )
            delta_queue.put_nowait(("error", None))

    async def event_stream():
        seq = 0

        def emit(kind: str, data: dict) -> str:
            nonlocal seq
            seq += 1
            return StreamEvent(kind, data, seq, request.analysis_run_id).encode_sse()

        yield emit("stage", {
            "id": "report_generation", "status": "running",
            "message": "Agent 正在核对数据并生成报告…", "detail": {},
        })
        generation_started = time.monotonic()
        deadline = generation_started + generation_options["timeout_sec"]
        first_delta_ms = None
        report_logger.info(
            "analysis_report_generation_started",
            run_id=request.analysis_run_id,
            model=target_llm["model"],
            automatic=bool(request.automatic),
            prompt_chars=len(prompt),
            max_tokens=generation_options["max_tokens"],
            timeout_sec=generation_options["timeout_sec"],
        )
        worker = asyncio.create_task(produce_deltas())
        parts = []
        try:
            while True:
                remaining_sec = deadline - time.monotonic()
                if remaining_sec <= 0:
                    report_logger.warning(
                        "analysis_report_generation_timed_out",
                        run_id=request.analysis_run_id,
                        model=target_llm["model"],
                        timeout_sec=generation_options["timeout_sec"],
                        response_chars=sum(len(part) for part in parts),
                    )
                    yield emit("terminal", {
                        "status": "failed",
                        "message": f"报告生成超过 {generation_options['timeout_sec']:g} 秒，已停止等待，数据结果不受影响。",
                    })
                    break
                try:
                    event_type, payload = await asyncio.wait_for(
                        delta_queue.get(), timeout=min(10, remaining_sec)
                    )
                except asyncio.TimeoutError:
                    if time.monotonic() >= deadline:
                        continue
                    yield emit("heartbeat", {"message": "Agent 仍在核对数据，报告生成中…"})
                    continue
                if event_type == "delta":
                    if first_delta_ms is None:
                        first_delta_ms = round((time.monotonic() - generation_started) * 1000)
                    parts.append(payload)
                    yield emit("delta", {"channel": "report", "delta": payload})
                    continue
                if event_type == "error":
                    yield emit("terminal", {"status": "failed", "message": "报告生成暂未完成，数据结果不受影响。"})
                    break
                analysis = "".join(parts).strip()
                if not analysis:
                    yield emit("terminal", {"status": "failed", "message": "报告未生成有效内容，数据结果不受影响。"})
                    break
                report = _persist_analysis_report(
                    db, owned_run, owned_artifacts, analysis, input_summary,
                    target_llm["model"], request.automatic,
                )
                prompt_tokens = get_token_count(prompt, target_llm["model"])
                completion_tokens = get_token_count(analysis, target_llm["model"])
                elapsed_ms = round((time.monotonic() - generation_started) * 1000)
                report_logger.info(
                    "analysis_report_generated",
                    run_id=request.analysis_run_id,
                    model=target_llm["model"],
                    automatic=bool(request.automatic),
                    elapsed_ms=elapsed_ms,
                    first_delta_ms=first_delta_ms,
                    prompt_chars=len(prompt),
                    response_chars=len(analysis),
                    max_tokens=generation_options["max_tokens"],
                )
                done_payload = {
                        "analysis": analysis,
                        "actual_model": target_llm["model"],
                        "report_id": report.id if report else None,
                        "report_verification": report.verification if report else None,
                        "report_claims": report.claims if report else [],
                        "token_usage": {
                            "prompt": prompt_tokens,
                            "completion": completion_tokens,
                            "total": prompt_tokens + completion_tokens,
                        },
                }
                yield emit("terminal", {"status": "completed", "result": done_payload})
                break
        finally:
            if not worker.done():
                worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


_SUGGESTIONS_CACHE_VERSION = "v2"


def _suggestions_cache_path(tenant_id: str, db_name: str) -> str:
    safe_db_name = db_name.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
    return os.path.join(DATA_DIR, f"suggestions_cache_{tenant_id}_{safe_db_name}_{_SUGGESTIONS_CACHE_VERSION}.json")


def _suggestions_identifier(value: object) -> str:
    """规范化物理标识符：去除反引号/引号/方括号并转为小写。"""
    return str(value or "").strip().strip("`\"[]() \t\n\r").lower()


def _parse_ddl_statements(content: str) -> list:
    """解析 CREATE TABLE，优先按 MySQL 方言（本系统渲染的 DDL 用反引号）。"""
    for dialect in ("mysql", ""):
        try:
            statements = sqlglot.parse(content, read=dialect or None, error_level="ignore")
            if any(isinstance(statement, exp.Create) for statement in statements):
                return statements
        except Exception:
            continue
    return []


def _collect_sensitive_identifiers(tenant_vn, known_table_names=None) -> set[str]:
    """收集推荐问题输出中不允许出现的物理表名与字段名（信息安全红线）。

    来源：调用方已拿到的实时表名 + 训练语料 DDL 中的表名/字段名。
    返回全小写集合；长度为 1 的标识符忽略，避免误伤正常业务文案。
    """
    identifiers: set[str] = set()
    for name in (known_table_names or []):
        cleaned = _suggestions_identifier(name)
        if len(cleaned) >= 2:
            identifiers.add(cleaned)
    try:
        training_data = tenant_vn.get_training_data()
        if training_data is not None and not training_data.empty:
            content_col = "content" if "content" in training_data.columns else None
            type_col = "training_data_type" if "training_data_type" in training_data.columns else None
            if content_col:
                for _, row in training_data.iterrows():
                    content = str(row.get(content_col) or "")
                    if type_col and str(row.get(type_col) or "") != "ddl":
                        continue
                    if not re.search(r"CREATE\s+TABLE", content, re.IGNORECASE):
                        continue
                    try:
                        for statement in _parse_ddl_statements(content):
                            if not isinstance(statement, exp.Create):
                                continue
                            schema = statement.this
                            table = schema.this if isinstance(schema, exp.Schema) else schema
                            table_name = _suggestions_identifier(getattr(table, "name", "") or "")
                            if len(table_name) >= 2:
                                identifiers.add(table_name)
                            for column in statement.find_all(exp.ColumnDef):
                                col_name = _suggestions_identifier(column.name)
                                if len(col_name) >= 2:
                                    identifiers.add(col_name)
                    except Exception:
                        continue
    except Exception:
        pass
    return identifiers


def _suggestion_leak_pattern(identifier: str):
    escaped = re.escape(identifier)
    if re.fullmatch(r"[A-Za-z0-9_]+", identifier):
        return re.compile(rf"\b{escaped}\b", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def _strip_leaking_suggestions(suggestions: list[dict], identifiers: set[str]) -> list[dict]:
    """删除 title/desc 中出现物理表名或字段名的推荐问题。

    LLM 可能无视 prompt 红线，这里做确定性兜底：物理标识符一旦原样
    出现在用户可见文案中，整条问题即被丢弃，绝不外泄库表结构。
    """
    if not identifiers:
        return suggestions or []
    leak_patterns = [
        _suggestion_leak_pattern(identifier)
        for identifier in sorted(identifiers, key=len, reverse=True)
    ]
    clean: list[dict] = []
    for suggestion in suggestions or []:
        if not isinstance(suggestion, dict):
            continue
        text = f"{suggestion.get('title') or ''} {suggestion.get('desc') or ''}"
        if any(pattern.search(text) for pattern in leak_patterns):
            continue
        clean.append(suggestion)
    return clean


@router.get("/api/suggestions")
def get_dynamic_suggestions(llm_id: str = None, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前数据源的动态推荐问题列表。

    优先级：磁盘缓存 > LLM 即时生成 > 内置兜底模板。
    返回 4 个推荐问题，每个包含 icon/title/desc 供前端卡片展示。
    当 LLM 不可用或数据源无表信息时，返回通用兜底问题。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    tenant_settings = _tenant_effective_settings(db, tenant)

    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")

    target_llm = next((llm for llm in saved_llms if llm["id"] == llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

    # 内置兜底推荐问题（无 LLM 可用时展示）
    default_suggestions = [
        {"icon": "", "title": "数据概览", "desc": "查询全表总数或核心指标的总和"},
        {"icon": "", "title": "趋势分析", "desc": "按时间维度展示核心业务的数据走势"},
        {"icon": "", "title": "排行榜单", "desc": "列出表现最好的 Top 10 数据"},
        {"icon": "", "title": "异常预警", "desc": "查找低于平均值或状态异常的记录"}
    ]

    try:
        current_db = app_state.active_db_names.get(tenant_id)
        if not current_db:
            return default_suggestions

        cache_file = _suggestions_cache_path(tenant_id, current_db)

        # 优先从缓存读取
        if os.path.exists(cache_file):
            with open(cache_file, "r", encoding="utf-8") as f:
                cached_suggestions = json.load(f)
            if len(cached_suggestions) >= 4:
                return random.sample(cached_suggestions, 4)
            elif len(cached_suggestions) > 0:
                return cached_suggestions

        if not saved_llms:
            return default_suggestions

        # LLM 即时生成推荐问题
        schema_summary = ""
        table_names: list[str] = []
        try:
            df_schema = app_state.get_vn(tenant_id).run_sql(
                "SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20"
            )
            table_names = [str(value) for value in df_schema.get("TABLE_NAME", [])]
            schema_summary = df_schema.to_string()
        except Exception:
            try:
                df_schema = app_state.get_vn(tenant_id).run_sql(
                    "SELECT name FROM sqlite_master WHERE type='table' LIMIT 20"
                )
                table_names = [str(value) for value in df_schema.get("name", [])]
                schema_summary = df_schema.to_string()
            except Exception:
                schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        prompt = f"""
        你是一个资深数据分析师。当前数据库的表结构如下：\n{schema_summary}\n
        请推测 12 个高质量的业务分析问题，输出严格的 JSON 数组。

        【出题红线与原则（极度重要）】：
        1. 防超时熔断：每一个问题必须自带明确且合理的时间范围限制（如"近30天"、"今年"、"上个月"、"最近一周"等），绝对禁止询问全量历史数据
        2. 图表完美渲染：为了能画出漂亮的柱状图或饼图，每个问题只能询问 1 个核心数值指标（例如：只能问"参与人数"，或只能问"积分总额"，绝对不能在同一个问题里同时问两者），并且搭配 1 到 2 个分类维度（如：按省份、按渠道、按日期分类）
        3. 规避语法错误：问题中尽量避免需要复杂同环比的提问（因为低版本数据库不支持窗口函数）
        4. JSON 格式：包含 icon (1个Emoji), title (10字内短标题), desc (能被直接转化为极简 SQL 的提问文字)
        5. 信息安全红线：title 和 desc 中绝对禁止出现任何物理表名、数据库表名、字段名、列名、schema 名或英文标识符；一律翻译成业务口语表达（如 orders→订单、amount→金额、customer_name→客户名称）。表结构信息仅供你内部理解，绝不能原样出现在输出文案中
        """

        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = tenant_settings.get("temperature_suggest", 0.8)
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=suggest_temp,
        )
        json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
        if json_str:
            suggestions = json.loads(json_str.group(0))
            # 信息安全兜底：LLM 即使无视红线，出现物理表名/字段名的问题也会被丢弃。
            suggestions = _strip_leaking_suggestions(
                suggestions,
                _collect_sensitive_identifiers(app_state.get_vn(tenant_id), table_names),
            )
            if suggestions:
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(suggestions, f, ensure_ascii=False, indent=2)
                return random.sample(suggestions, 4) if len(suggestions) >= 4 else suggestions

        return default_suggestions

    except Exception as e:
        print(f"自动生成推荐问题失败: {e}")
        return default_suggestions


def _default_question_suggestions() -> list[dict]:
    return [
        {"icon": "📊", "title": "销售统计", "desc": "统计今年每月销售额趋势"},
        {"icon": "🏆", "title": "客户排行", "desc": "查询近30天消费金额最高的前10名客户"},
        {"icon": "📈", "title": "增长分析", "desc": "统计最近6个月新增会员数量趋势"},
        {"icon": "🛒", "title": "商品分析", "desc": "查询本月销量最高的前10个商品"},
    ]


@router.post("/api/refresh_suggestions")
def refresh_suggestions(request: RefreshSuggestionsRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    根据活跃数据源的表结构，生成推荐问题列表。

    让 LLM 分析当前数据库中有哪些表，并基于表名列名生成
    自然语言的提问建议，帮助用户快速上手。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    tenant_settings = _tenant_effective_settings(db, tenant)
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
    if not target_llm and saved_llms:
        target_llm = saved_llms[0]
    if not target_llm:
        raise HTTPException(status_code=400, detail="未配置可用大模型")

    client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])

    # 获取当前数据源的表名列表作为推荐素材
    active_db_name = app_state.active_db_names.get(tenant_id, "")
    tenant_vn = app_state.get_vn(tenant_id)
    table_names = []
    try:
        training_data = tenant_vn.get_training_data()
        if training_data is not None and not training_data.empty:
            if 'training_data_type' in training_data.columns:
                ddl_df = training_data[training_data['training_data_type'] == 'ddl']
                for ddl in ddl_df['content'].tolist():
                    match = re.search(r"CREATE\s+TABLE\s+([^\(]+?)\s*\(", ddl, re.IGNORECASE)
                    if match:
                        t_name = match.group(1).strip(" `\"'[]\n\r\t")
                        table_names.append(t_name)
    except Exception:
        pass

    tables_str = ", ".join(table_names) if table_names else "未知表"

    # 生成与 GET /api/suggestions 一致的 {icon, title, desc} 格式
    prompt = f"""数据源 {active_db_name} 有以下表：{tables_str}。
请生成 6~8 条高质量的业务分析问题。
输出严格 JSON 数组，格式：
[{{"icon": "🎯", "title": "10字内短标题", "desc": "可被直接转化为极简 SQL 的自然语言提问，必须包含时间范围限制"}}]

出题原则：
1. 每个问题必须自带明确的时间范围限制（如"近30天"、"今年"等），禁止全量查询
2. 每个问题只能询问 1 个核心数值指标，搭配 1~2 个分类维度
3. 信息安全红线：title 和 desc 中绝对禁止出现任何物理表名、数据库表名、字段名、列名、schema 名或英文标识符；一律翻译成业务口语表达（如 orders→订单、amount→金额、customer_name→客户名称）。上面的表名/字段名仅供你内部理解，绝不能原样出现在输出文案中
4. icon 字段必须使用一个与其提问内容高度匹配的 Emoji，如：数据总览→📊，趋势分析→📈，排行榜→🏆，用户/会员→👤，销售额/金额→💰，订单→📦，转化率/百分比→📉，异常/预警→⚠️，时间/日期→📅，地理位置→📍，评分/等级→⭐，产品/商品→🛒"""

    try:
        resp = client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
        )
        json_match = re.search(r'\[.*\]', resp.choices[0].message.content, re.DOTALL)
        suggestions = json.loads(json_match.group()) if json_match else []
    except Exception as e:
        print(f"刷新推荐问题失败，已降级默认推荐: {e}")
        suggestions = _default_question_suggestions()

    # 信息安全兜底：LLM 即使无视红线，出现物理表名/字段名的问题也会被丢弃。
    suggestions = _strip_leaking_suggestions(
        suggestions,
        _collect_sensitive_identifiers(tenant_vn, table_names),
    )
    if not suggestions:
        suggestions = _default_question_suggestions()

    # 写入缓存（全量），供 GET /api/suggestions 随机抽样复用
    if suggestions:
        try:
            cache_file = _suggestions_cache_path(tenant_id, active_db_name)
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(suggestions, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # 前端每次只展示 4 条——缓存全量、响应抽样
    return {"suggestions": random.sample(suggestions, min(4, len(suggestions))) if len(suggestions) >= 4 else suggestions}


@router.post("/api/extract_rule")
async def extract_rule_from_history(request: ExtractRuleRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    从问答历史中提取业务规则。

    让 LLM 分析用户的历史问答对，自动提炼出其中隐含的业务逻辑、
    术语定义和计算公式，辅助构建知识库。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    tenant_settings = _tenant_effective_settings(db, tenant)
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
    if not target_llm:
        raise HTTPException(status_code=400, detail="未配置可用大模型")

    client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
    history_text = json.dumps(request.history, ensure_ascii=False)
    prompt = f"从以下问答历史中提取业务规则和术语定义。输出 JSON 数组：[{{'rule': '规则描述'}}]\n\n历史：{history_text}"
    resp = client.chat.completions.create(
        model=target_llm["model"],
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2
    )
    try:
        json_match = re.search(r'\[.*\]', resp.choices[0].message.content, re.DOTALL)
        rules = json.loads(json_match.group()) if json_match else []
    except Exception:
        rules = []
    return {"rules": rules}


@router.post("/api/answer_feedback")
async def record_answer_feedback(request: AnswerFeedbackRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    记录用户对 AI 回答的反馈（点赞/踩/取消点踩）。

    将有效反馈持久化到 JSON 文件和审计数据库，
    用于后续个性化 prompt 优化和回答质量追踪。
    取消点踩时会从 JSON 文件移除对应的 dislike 记录，避免污染后续自动化分析。
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]
    should_remember = False
    memory_signature = ""

    with feedback_lock:
        records = load_feedback_records()
        deleted_count = 0

        if request.feedback_type == "cancel_dislike":
            remaining_records = [
                record for record in records
                if not is_same_answer_feedback(record, tenant_id, username, request)
            ]
            deleted_count = len(records) - len(remaining_records)
            records = remaining_records
        else:
            memory_signature = "|".join([
                str(request.query or "").strip(),
                str(request.sql or "").strip(),
                str(request.business_logic or "").strip(),
                str(request.result_summary or request.answer or "").strip(),
            ])
            should_remember = request.feedback_type == "like" and not any(
                record.get("feedback_type") == "like"
                and record.get("memory_signature") == memory_signature
                and record.get("tenant_id") == tenant_id
                and record.get("username") == username
                and record.get("knowledge_memory_saved") is True
                for record in records
            )
            records.append({
                "tenant_id": tenant_id,
                "username": username,
                "query": request.query,
                "answer": request.answer,
                "sql": request.sql,
                "feedback_type": request.feedback_type,
                "feedback_reason": request.feedback_reason,
                "memory_signature": memory_signature,
                "knowledge_memory_saved": False,
                "timestamp": time.time()
            })
            # 保留最近 500 条记录
            if len(records) > 500:
                records = records[-500:]

        save_feedback_records(records)

    update_qa_feedback_log(tenant_id, username, request.query, request.feedback_type)
    memory_saved = False
    memory_error = None
    knowledge_items = []
    if should_remember:
        try:
            business_kb_vn = app_state.get_business_kb_vn(tenant_id)
            tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
            tenant_settings = _tenant_effective_settings(db, tenant)
            saved_llms = tenant_settings.get("saved_llms", [])
            default_llm_id = tenant_settings.get("default_llm_id", "")
            target_llm = next((llm for llm in saved_llms if llm.get("id") == default_llm_id), None)
            if not target_llm:
                raise RuntimeError("未配置可用于业务知识提炼的大模型")
            knowledge_items = await asyncio.to_thread(
                extract_positive_feedback_knowledge,
                OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"]),
                target_llm["model"],
                request,
            )
            for item in knowledge_items:
                await asyncio.to_thread(
                    business_kb_vn.train,
                    documentation=build_positive_feedback_memory(tenant_id, item),
                )
            memory_saved = True
            with feedback_lock:
                records = load_feedback_records()
                for record in reversed(records):
                    if (
                        record.get("memory_signature") == memory_signature
                        and record.get("tenant_id") == tenant_id
                        and record.get("username") == username
                    ):
                        record["knowledge_memory_saved"] = True
                        break
                save_feedback_records(records)
        except Exception as exc:
            memory_error = str(exc)
            print(f"[反馈记忆] 自动写入知识库失败: {memory_error}")
    if request.feedback_type == "cancel_dislike":
        print(f"[反馈记录] 用户取消点踩，已从 answer_feedback.json 删除 {deleted_count} 条记录。")
        return {"status": "success", "deleted_count": deleted_count}
    return {
        "status": "success",
        # A repeated like is already represented in the knowledge base; expose
        # it as successful to keep the client feedback flow idempotent.
        "knowledge_memory_saved": memory_saved or (request.feedback_type == "like" and not should_remember),
        "knowledge_memory_reused": request.feedback_type == "like" and not should_remember,
        "knowledge_item_count": len(knowledge_items) if should_remember and memory_error is None else 0,
        "knowledge_memory_error": memory_error,
    }
