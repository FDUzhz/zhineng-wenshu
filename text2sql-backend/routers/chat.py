"""
SQL 生成与问答核心路由模块。

本模块是 Text2SQL 系统的核心引擎，包含：
- 审计日志引擎：记录所有问答到 SQLite 日志文件
- SQL 安全与限流：自动追加 LIMIT、危险关键字拦截
- AST 租户隔离注入：基于 sqlglot 的 SQL 语法树级别 CustomerId 注入
- 缓存系统：精确 SQL 缓存 + RAG 相似问题缓存（TTL + LRU）
- RAG 混合检索：向量检索 + 关键词检索 + 加权重排序
- SQL 生成管线：多轮 LLM 调用 + think 提取 + 语法审查 + 安全检查 + 执行
- SSE 流式响应：通过 asyncio.Queue 实现跨线程进度推送
- 复杂问题委派：将复杂问题路由到 complex_engine 的多智能体管线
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
from core.config import DATA_DIR, get_default_tenant_settings, get_effective_tenant_settings
from core.logging import get_logger
from core.security import get_current_user
from core.vanna_custom import normalize_customer_id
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

import sqlglot
from sqlglot import exp

# =====================================================================
# 审计日志引擎 (Audit Logger)
# =====================================================================
# 使用独立的 SQLite 文件存储所有问答记录，支持后续分析和反馈追踪

import sqlite3
import datetime

QA_LOG_DB = os.path.join(DATA_DIR, "qa_audit_log.db")
SQL_FAILURE_LOG_FILE = os.path.join(DATA_DIR, "sql_failure_samples.jsonl")
logger = get_logger(component="chat")


def get_token_count(text: str, model="gpt-3.5-turbo"):
    """
    精确计算文本的 token 数量。

    使用 tiktoken 库按模型编码计算，用于追踪 LLM API 的 token 消耗。
    如果模型对应的 encoding 不可用，回退到 cl100k_base 编码。

    Args:
        text: 待计算文本
        model: OpenAI 模型名

    Returns:
        int: token 数量
    """
    if not text:
        return 0
    try:
        try:
            encoding = tiktoken.encoding_for_model(model)
        except KeyError:
            encoding = tiktoken.get_encoding("cl100k_base")
        return len(encoding.encode(str(text)))
    except Exception:
        # Token accounting is observability only. A first-time tiktoken model
        # cache miss must never turn a successful query into a network failure.
        # This conservative bilingual approximation is explicitly marked as
        # estimated by callers when provider usage is unavailable.
        raw = str(text)
        cjk = len(re.findall(r"[\u3400-\u9fff]", raw))
        other = max(0, len(raw) - cjk)
        return cjk + max(1, (other + 3) // 4)


def _as_int_token(value) -> int | None:
    """Return token values from SDK/model objects without trusting mock objects."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return None


def new_token_usage() -> dict:
    """Create a token usage accumulator compatible with the existing frontend."""
    return {
        "user": 0,
        "ai": 0,
        "prompt": 0,
        "completion": 0,
        "total": 0,
        "estimated": False,
    }


def merge_token_usage(*usages: dict | None) -> dict:
    """Merge multiple token usage dictionaries."""
    merged = new_token_usage()
    for usage in usages:
        if not usage:
            continue
        for key in ("user", "ai", "prompt", "completion", "total"):
            merged[key] += _as_int_token(usage.get(key)) or 0
        merged["estimated"] = bool(merged["estimated"] or usage.get("estimated"))
    if not merged["total"]:
        merged["total"] = merged["prompt"] + merged["completion"]
    if not merged["ai"]:
        merged["ai"] = merged["completion"]
    return merged


def add_token_usage(target: dict, usage: dict | None):
    """Accumulate token usage in-place."""
    merged = merge_token_usage(target, usage)
    target.clear()
    target.update(merged)


def extract_llm_token_usage(response, prompt: str, content: str, model: str) -> dict:
    """
    Extract token usage from an LLM response, falling back to tiktoken estimates.

    OpenAI-compatible providers do not always return usage, especially in tests
    or proxy deployments. The fallback keeps accounting non-zero and explicit.
    """
    usage_obj = getattr(response, "usage", None)
    prompt_tokens = _as_int_token(getattr(usage_obj, "prompt_tokens", None)) if usage_obj else None
    completion_tokens = _as_int_token(getattr(usage_obj, "completion_tokens", None)) if usage_obj else None
    total_tokens = _as_int_token(getattr(usage_obj, "total_tokens", None)) if usage_obj else None
    estimated = False

    if prompt_tokens is None:
        prompt_tokens = get_token_count(prompt or "", model)
        estimated = True
    if completion_tokens is None:
        completion_tokens = get_token_count(content or "", model)
        estimated = True
    if total_tokens is None:
        total_tokens = prompt_tokens + completion_tokens
        estimated = True

    return {
        "user": 0,
        "ai": completion_tokens,
        "prompt": prompt_tokens,
        "completion": completion_tokens,
        "total": total_tokens,
        "estimated": estimated,
    }


def init_audit_db():
    """
    初始化审计日志数据库。

    创建 qa_logs 表（如不存在），包含租户、用户、问题、答案、
    SQL、涉及表名、耗时、模型、反馈等完整字段。
    如果 SQLite 文件不存在则自动创建。
    """
    with sqlite3.connect(QA_LOG_DB) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS qa_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT,
                username TEXT,
                query TEXT,
                answer TEXT,
                generated_sql TEXT,
                used_tables TEXT,
                elapsed_time REAL,
                actual_model TEXT,
                feedback TEXT,
                created_at DATETIME
            )
        """)
        cols = [row[1] for row in conn.execute("PRAGMA table_info(qa_logs)").fetchall()]
        if "query_trace" not in cols:
            conn.execute("ALTER TABLE qa_logs ADD COLUMN query_trace TEXT")


init_audit_db()


def log_qa_record(tenant_id, username, query, answer, sql, tables, elapsed_time, model, query_trace=None, enable=True):
    """
    增量写入一条问答审计记录。

    每次 SQL 生成成功后调用，记录完整的问答上下文，
    用于后续分析 SQL 准确率、用户满意度、token 消耗等指标。

    Args:
        enable: 全局审计开关，False 时静默跳过
    """
    if not enable:
        return
    tables_str = ",".join(tables) if tables else ""
    created_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with sqlite3.connect(QA_LOG_DB) as conn:
            conn.execute("""
                INSERT INTO qa_logs
                (tenant_id, username, query, answer, generated_sql, used_tables, elapsed_time, actual_model, created_at, query_trace)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                tenant_id, username, query, answer, sql or "", tables_str, elapsed_time,
                model, created_at, json.dumps(query_trace or [], ensure_ascii=False, default=str)
            ))
    except Exception as e:
        print(f"[审计日志] 记录问答失败: {e}")


def log_sql_failure_sample(
    tenant_id: str,
    username: str,
    query: str,
    dialect: str,
    error: str,
    sql: str | None = None,
    query_trace=None,
    matched_rules=None,
    matched_experiences=None,
    enable=True,
):
    """将 SQL 失败样本写入 JSONL，便于后续批量分析和补测试。"""
    if not enable:
        return
    sample = {
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tenant_id": tenant_id,
        "username": username,
        "query": query,
        "dialect": dialect,
        "error": error,
        "sql": sql or "",
        "matched_rules_count": len(matched_rules or []),
        "matched_experiences_count": len(matched_experiences or []),
        "query_trace": query_trace or [],
    }
    try:
        with open(SQL_FAILURE_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(sample, ensure_ascii=False, default=str) + "\n")
    except Exception as e:
        print(f"[失败样本] 记录失败样本失败: {e}")


def update_qa_feedback_log(tenant_id, username, query, feedback_type, enable=True):
    """
    更新最近一次问答记录的反馈状态。

    当用户点赞/踩时，精准定位该用户最近一次提出的同一问题，
    将反馈类型（like/dislike）写入审计日志。

    Args:
        feedback_type: "like"、"dislike" 或 "cancel_dislike"
        enable: 全局审计开关
    """
    if not enable:
        return
    try:
        with sqlite3.connect(QA_LOG_DB) as conn:
            conn.execute("""
                UPDATE qa_logs
                SET feedback = ?
                WHERE id = (
                    SELECT id FROM qa_logs
                    WHERE tenant_id = ? AND username = ? AND query = ?
                    ORDER BY created_at DESC
                    LIMIT 1
                )
            """, (None if feedback_type == "cancel_dislike" else feedback_type, tenant_id, username, query))
            print(f"[审计日志] 已将反馈 [{feedback_type}] 增量更新至日志文件中。")
    except Exception as e:
        print(f"[审计日志] 更新反馈失败: {e}")

# =====================================================================


def _quote_sql_literal(value: str) -> str:
    """Quote a string literal for generated SQL conditions."""
    return str(value).replace("'", "''")


def _normalize_sql_table_name(name: str) -> str:
    """Normalize SQL table identifiers for matching DDL tables with AST refs."""
    if not name:
        return ""
    normalized = str(name).strip().strip("`\"[]")
    if "." in normalized:
        normalized = normalized.split(".")[-1].strip("`\"[]")
    return normalized.lower()


def extract_tables_with_column_from_ddl(ddl_text: str, column_name: str = "CustomerId") -> set[str]:
    """
    从 prompt/DDL 文本中识别包含指定字段的物理表。

    只依赖 CREATE TABLE 片段，避免把租户条件注入到没有 CustomerId 的
    派生表、聚合子查询或维表上。
    """
    tables = set()
    if not ddl_text:
        return tables

    create_pattern = re.compile(
        r"CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"(?P<table>(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?)\s*\(",
        re.IGNORECASE | re.DOTALL,
    )
    col_pattern = re.compile(
        rf"^\s*[`\"\[]?{re.escape(column_name)}[`\"\]]?\s+",
        re.IGNORECASE | re.MULTILINE,
    )

    matches = list(create_pattern.finditer(ddl_text))
    for idx, match in enumerate(matches):
        table_name = _normalize_sql_table_name(match.group("table"))
        if not table_name:
            continue
        next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(ddl_text)
        ddl_block = ddl_text[match.start():next_start]
        if col_pattern.search(ddl_block):
            tables.add(table_name)

    return tables


def _select_from_expression(select: exp.Select):
    return select.args.get("from") or select.args.get("from_")


def _immediate_table_refs(select: exp.Select) -> list[tuple[str, str]]:
    """Return (alias_or_name, table_name) for physical tables directly used by a SELECT."""
    refs = []
    from_exp = _select_from_expression(select)
    if from_exp and isinstance(from_exp.this, exp.Table):
        refs.append((from_exp.this.alias_or_name, _normalize_sql_table_name(from_exp.this.name)))

    for join in select.args.get("joins") or []:
        join_target = getattr(join, "this", None)
        if isinstance(join_target, exp.Table):
            refs.append((join_target.alias_or_name, _normalize_sql_table_name(join_target.name)))

    return [(alias, name) for alias, name in refs if alias and name]


def _is_isolation_column(expr_node, isolate_col: str) -> bool:
    return isinstance(expr_node, exp.Column) and (expr_node.name or "").lower() == isolate_col.lower()


def _literal_matches_tenant(expr_node, tenant_id: str) -> bool:
    if isinstance(expr_node, exp.Literal):
        return str(expr_node.this).strip("'\"") == str(tenant_id)
    return str(expr_node).strip("'\"") == str(tenant_id)


def _has_tenant_isolation_condition(expression, tenant_id: str, isolate_col: str = "CustomerId") -> bool:
    """Detect whether SQL already contains CustomerId = tenant_id."""
    for eq in expression.find_all(exp.EQ):
        left = getattr(eq, "left", None)
        right = getattr(eq, "right", None)
        if _is_isolation_column(left, isolate_col) and _literal_matches_tenant(right, tenant_id):
            return True
        if _is_isolation_column(right, isolate_col) and _literal_matches_tenant(left, tenant_id):
            return True
    return False


def auto_inject_tenant_isolation(
    raw_sql: str,
    tenant_id: str,
    isolate_col: str = "CustomerId",
    dialect: str = "mysql",
    eligible_tables: set[str] | None = None,
) -> str:
    """
    使用 AST 解析器为 SQL 中的每个查询块注入租户隔离条件。

    这是多租户数据安全的最后一道防线：
    1. 将 SQL 解析为 sqlglot AST 语法树
    2. 遍历所有 SELECT 查询块（包括子查询）
    3. 找到每个查询块的 FROM 主表别名
    4. 追加 WHERE alias.CustomerId = 'tenant_id' 条件

    如果 AST 解析失败（如 LLM 生成了畸形 SQL），返回 None
    交由调用方执行物理拦截。

    Args:
        raw_sql: 原始 SQL 语句
        tenant_id: 租户 ID，用作 CustomerId 的过滤值
        isolate_col: 隔离列名，默认 "CustomerId"
        dialect: SQL 方言

    Returns:
        str | None: 注入后的安全 SQL，或 None 表示解析失败需物理拦截
    """
    try:
        # 将字符串解析为 AST 语法树
        expression = sqlglot.parse_one(raw_sql, read=dialect)

        eligible_tables = {_normalize_sql_table_name(t) for t in eligible_tables} if eligible_tables is not None else None
        eligible_tables = {t for t in eligible_tables} if eligible_tables is not None else None
        injected_count = 0
        referenced_tables = set()

        # 遍历所有的 SELECT 查询块（包括主查询和所有子查询）
        for select in expression.find_all(exp.Select):
            for table_alias, table_name in _immediate_table_refs(select):
                referenced_tables.add(table_name)
                if eligible_tables is not None and table_name.lower() not in eligible_tables:
                    continue

                isolation_condition = f"{table_alias}.{isolate_col} = '{_quote_sql_literal(tenant_id)}'"
                select.where(isolation_condition, copy=False, append=True)
                injected_count += 1

        if eligible_tables is not None and injected_count == 0:
            if _has_tenant_isolation_condition(expression, str(tenant_id), isolate_col):
                print(
                    f"[AST 隔离] SQL 已包含 {isolate_col} = {tenant_id}，无需重复注入。"
                    f" SQL引用表={sorted(referenced_tables)}，可注入表={sorted(eligible_tables)}"
                )
            else:
                print(
                    f"[AST 隔离] SQL 未引用带 {isolate_col} 的物理表，跳过租户条件注入。"
                    f" SQL引用表={sorted(referenced_tables)}，可注入表={sorted(eligible_tables)}"
                )

        # 将修改后的语法树重新转回 SQL 字符串
        return expression.sql(dialect=dialect, pretty=True)

    except Exception as e:
        print(f"[AST 解析失败] 无法安全注入隔离条件: {e}")
        return None


router = APIRouter()
FEEDBACK_FILE = os.path.join(DATA_DIR, "answer_feedback.json")
feedback_lock = Lock()

# SQL 执行线程池：用于在后台线程中执行阻塞的 SQL 查询，避免阻塞事件循环
SQL_EXECUTOR_MAX_WORKERS = int(os.getenv("SQL_EXECUTOR_MAX_WORKERS", "24"))
SQL_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=SQL_EXECUTOR_MAX_WORKERS)
# Source previews must never queue ahead of the user's primary SQL.
SOURCE_PREVIEW_MAX_WORKERS = int(os.getenv("SOURCE_PREVIEW_MAX_WORKERS", "3"))
SOURCE_PREVIEW_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=SOURCE_PREVIEW_MAX_WORKERS)

# 规则表名强校验开关：启用后 AI 的 SQL 必须包含业务规则中"必须/只能"使用的表
ENABLE_RULE_STRICT_TABLE_CHECK = os.getenv("ENABLE_RULE_STRICT_TABLE_CHECK", "false").lower() == "true"

# 缓存 TTL 配置
SQL_EXACT_CACHE_TTL_SEC = int(os.getenv("SQL_EXACT_CACHE_TTL_SEC", "1800"))
RAG_SIMILAR_CACHE_TTL_SEC = int(os.getenv("RAG_SIMILAR_CACHE_TTL_SEC", "300"))
cache_lock = Lock()
exact_sql_cache = {}     # 精确 SQL 缓存: {cache_key: {"sql": str, "source": str, "ts": float}}
rag_similar_cache = {}   # RAG 相似问题缓存: {cache_key: {"items": list, "ts": float}}


def _elapsed_ms(start_time: float) -> int:
    """Return elapsed milliseconds for lightweight request tracing."""
    return int((time.time() - start_time) * 1000)


def create_chat_completion_with_wall_timeout(
    client,
    request_kwargs: dict,
    wall_timeout_sec: float | None = None,
):
    """Call an OpenAI-compatible endpoint with a real wall-clock deadline.

    The synchronous SDK timeout is an HTTP phase timeout and cannot be
    interrupted by ``Future.cancel()`` once a worker thread is blocked.  For
    real OpenAI clients, issue the request through a short-lived async client
    and wrap it in ``asyncio.wait_for`` so deadline expiry cancels and closes
    the underlying HTTP request.  Mock/custom clients retain the synchronous
    path, which also preserves compatibility with existing adapters.
    """
    timeout = None if wall_timeout_sec is None else max(0.05, float(wall_timeout_sec))
    if timeout is None or not isinstance(client, OpenAI):
        return client.chat.completions.create(**request_kwargs)

    async def _request():
        client_kwargs = {
            "api_key": client.api_key,
            "base_url": str(client.base_url),
            "timeout": timeout,
            "max_retries": 0,
        }
        organization = getattr(client, "organization", None)
        project = getattr(client, "project", None)
        if organization:
            client_kwargs["organization"] = organization
        if project:
            client_kwargs["project"] = project

        async_kwargs = dict(request_kwargs)
        async_kwargs["timeout"] = timeout
        async with AsyncOpenAI(**client_kwargs) as async_client:
            return await asyncio.wait_for(
                async_client.chat.completions.create(**async_kwargs),
                timeout=timeout,
            )

    # Production callers execute this synchronous pipeline in worker threads,
    # so no event loop is active here. Fail clearly if a future caller violates
    # that contract instead of silently falling back to a non-cancellable call.
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        try:
            return asyncio.run(_request())
        except asyncio.TimeoutError as exc:
            raise TimeoutError(f"LLM 请求达到墙钟时限（{timeout:.3f}s）") from exc
    raise RuntimeError("同步 SQL/复杂分析管线不能在事件循环线程内直接调用 LLM")


def normalize_question_text(text: str) -> str:
    """
    归一化问题文本：去首尾空白 → 小写 → 合并多余空格。

    用于缓存 key 构建和相似问题精确匹配。
    """
    return " ".join((text or "").strip().lower().split())


def build_question_cache_key(tenant_id: str, db_name: str, llm_id: str, question: str) -> str:
    """
    构建问题级别的缓存唯一键。

    组合 (tenant_id, db_name, llm_id, normalized_question)，
    确保不同租户、不同数据源、不同 LLM 的缓存完全隔离。
    """
    normalized_q = normalize_question_text(question)
    return f"{tenant_id}::{db_name or ''}::{llm_id or ''}::{normalized_q}"


def _brief_rule_name(rule_text: str, max_len: int = 24) -> str:
    """
    将一条业务规则压缩成"首个分句"作为用户可读的短名称。

    规则正文通常以「XX 必须…」「XX 严禁…」开头，首句即口径要点，
    比整段塞进进度消息更适合展示。
    """
    text = str(rule_text or "").strip()
    if not text:
        return "业务规则"
    first = re.split(r"[，,。；;\n]", text, maxsplit=1)[0].strip()
    if not first:
        first = text[:max_len]
    if len(first) > max_len:
        first = first[:max_len] + "…"
    return first


def _join_preview(names, limit: int = 5) -> str:
    """将标识符列表用中文顿号连接，超出上限时以省略号收尾。"""
    names = [str(n).strip() for n in names if n is not None and str(n).strip()]
    if not names:
        return ""
    body = "、".join(names[:limit])
    return body + "…" if len(names) > limit else body


def _get_source_error_message(error: Exception) -> str:
    detail = getattr(error, "detail", None)
    if detail:
        return str(detail)
    return str(error) or error.__class__.__name__


def _mask_source_for_trace(source: dict | None) -> dict:
    if not source:
        return {}
    return {
        "id": source.get("id", ""),
        "name": source.get("name", ""),
        "db_type": source.get("db_type", ""),
        "host": source.get("host", ""),
        "port": source.get("port", ""),
        "database": source.get("database", ""),
        "sqlite_path": source.get("sqlite_path", ""),
        "csv_path": source.get("csv_path", ""),
        "csv_table_name": source.get("csv_table_name", ""),
    }


def _resolve_saved_data_source(settings: dict) -> tuple[dict | None, str]:
    """Pick the tenant's persisted default data source, falling back to the first saved source."""
    settings = settings or {}
    sources = settings.get("saved_data_sources") or []
    default_source_id = settings.get("default_data_source_id") or ""

    if default_source_id:
        source = next((s for s in sources if s.get("id") == default_source_id), None)
        if source:
            return source, "default_data_source"
        return None, "default_data_source_not_found"

    if sources:
        return sources[0], "first_saved_data_source"
    return None, "no_saved_data_source"


def _prune_expired_cache(cache_map: dict, ttl_sec: int, now_ts: float):
    """
    清理缓存中已过期的条目。

    遍历缓存字典，移除所有 (当前时间 - 记录时间) > TTL 的条目。
    在每次缓存读取时调用，实现惰性过期淘汰。
    """
    expired_keys = [k for k, v in cache_map.items() if now_ts - v.get("ts", 0) > ttl_sec]
    for k in expired_keys:
        cache_map.pop(k, None)


def get_cached_exact_sql(cache_key: str) -> str:
    """
    从精确 SQL 缓存中查找已缓存的 SQL。

    命中时刷新时间戳（LRU 语义），返回缓存的 SQL 字符串。
    未命中返回空字符串。
    """
    now_ts = time.time()
    with cache_lock:
        _prune_expired_cache(exact_sql_cache, SQL_EXACT_CACHE_TTL_SEC, now_ts)
        hit = exact_sql_cache.get(cache_key)
        if not hit:
            return ""
        hit["ts"] = now_ts  # 刷新时间戳
        return hit.get("sql", "")


def set_cached_exact_sql(cache_key: str, sql: str, source: str = "llm"):
    """
    将成功执行的 SQL 写入精确缓存。

    Args:
        source: 缓存来源标记，如 "llm" 或 "pipeline"
    """
    if not sql:
        return
    now_ts = time.time()
    with cache_lock:
        exact_sql_cache[cache_key] = {"sql": sql, "source": source, "ts": now_ts}


def get_cached_rag_similar(cache_key: str):
    """
    从 RAG 缓存中查找相似问题列表。

    命中时刷新时间戳，返回缓存的 items 列表。
    未命中返回 None（与空列表有区别，用于判断是否需要重新检索）。
    """
    now_ts = time.time()
    with cache_lock:
        _prune_expired_cache(rag_similar_cache, RAG_SIMILAR_CACHE_TTL_SEC, now_ts)
        hit = rag_similar_cache.get(cache_key)
        if not hit:
            return None
        hit["ts"] = now_ts
        return hit.get("items")


def set_cached_rag_similar(cache_key: str, items: list):
    """将 RAG 相似问题结果写入缓存。"""
    now_ts = time.time()
    with cache_lock:
        rag_similar_cache[cache_key] = {"items": items or [], "ts": now_ts}


def invalidate_question_caches(cache_key: str):
    """Invalidate generated SQL and retrieval caches without mutating training data."""
    with cache_lock:
        exact_sql_cache.pop(cache_key, None)
        rag_similar_cache.pop(cache_key, None)


def load_feedback_records():
    """
    从 JSON 文件加载用户反馈记录。

    反馈文件位于 DATA_DIR/answer_feedback.json，
    存储了用户的历史点赞/踩记录，用于个性化 LLM prompt 优化。
    """
    if not os.path.exists(FEEDBACK_FILE):
        return []
    try:
        with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_feedback_records(records: list):
    """将用户反馈记录持久化到 JSON 文件。"""
    with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)


def is_same_answer_feedback(record: dict, tenant_id: str, username: str, request: AnswerFeedbackRequest) -> bool:
    """判断一条反馈记录是否对应当前要撤销的点踩。"""
    return (
        record.get("tenant_id") == tenant_id
        and record.get("username") == username
        and record.get("query") == request.query
        and record.get("answer") == request.answer
        and record.get("sql") == request.sql
        and record.get("feedback_type") == "dislike"
    )


def build_feedback_instruction(username: str) -> str:
    """
    构建用户反馈学习偏好指令。

    从历史反馈中提取当前用户的偏好模式：
    - 获取最近 3 条点赞记录：总结用户偏好的回答风格
    - 点踩记录暂不启用（避免负反馈循环）

    将偏好指令注入 LLM prompt，使回答更贴合用户习惯。

    Args:
        username: 当前登录用户名

    Returns:
        str: 格式化的反馈偏好指令文本，无反馈记录时为空字符串
    """
    records = load_feedback_records()
    if not records:
        return ""

    current_user = username or "default_user"
    user_records = [r for r in records if r.get("username") == current_user]
    liked = [r for r in reversed(user_records) if r.get("feedback_type") == "like"][:3]
    disliked = [r for r in reversed(user_records) if r.get("feedback_type") == "dislike"][:3]

    if not liked and not disliked:
        return ""

    lines = ["【用户反馈学习偏好】"]
    if liked:
        lines.append("用户近期点赞偏好（优先参考）：")
        for idx, item in enumerate(liked, start=1):
            q = (item.get("query") or "").strip()[:80]
            a = (item.get("answer") or "").strip().replace("\n", " ")[:120]
            lines.append(f"{idx}. 问题: {q}；用户认可的回答风格: {a}")

    # 点踩记录当前仅在收集阶段，暂不启用反向提示
    # if disliked:
    #     lines.append("用户近期点踩问题（避免重复）：")
    #     for idx, item in enumerate(disliked, start=1):
    #         q = (item.get("query") or "").strip()[:80]
    #         a = (item.get("answer") or "").strip().replace("\n", " ")[:120]
    #         lines.append(f"{idx}. 问题: {q}；不满意点参考: {a}")

    lines.append("请在本次回答中尽量贴合用户点赞风格，并避免重现点踩中的表达或推理方式。")
    return "\n".join(lines)


# =====================================================================
# SQL 安全与限流拦截器
# =====================================================================


def enforce_sql_limit(sql: str, max_limit: int = 500, dialect: str = "mysql") -> str:
    """
    对无 LIMIT 的 SELECT 语句自动追加 LIMIT 限制。

    防止全表扫描返回海量数据导致内存溢出。
    跳过以下情况：
    - 已含 LIMIT 的查询
    - 聚合函数查询（COUNT/SUM/AVG/MAX/MIN），除非含 GROUP BY

    Args:
        sql: 原始 SQL
        max_limit: 最大返回行数

    Returns:
        str: 可能追加了 LIMIT 的 SQL
    """
    clean_sql = sql.strip().strip(";")
    upper_sql = clean_sql.upper()

    if not re.match(r"^(SELECT|WITH)\b", upper_sql) or re.search(r"\bLIMIT\b", upper_sql):
        return clean_sql

    # 聚合函数无 GROUP BY 时只返回一行，无需 LIMIT
    if re.match(r'^SELECT\s+(COUNT|SUM|AVG|MAX|MIN)\s*\(', upper_sql) and "GROUP BY" not in upper_sql:
        return clean_sql

    print(f"[安全防御] 拦截到无限制查询，已自动追加 LIMIT {max_limit}")
    if (dialect or "").lower() == "clickhouse":
        body, settings_tail, format_tail = _split_clickhouse_tail(clean_sql)
        return _join_clickhouse_tail(f"{body} LIMIT {max_limit}", settings_tail, format_tail)
    return f"{clean_sql} LIMIT {max_limit}"


def strip_sql_fence(raw_sql: str) -> str:
    """
    去除 LLM 响应中的 SQL 代码块标记。

    处理 ```sql ... ``` 和 ``` ... ``` 两种格式，
    确保提取出纯净的 SQL 语句。
    """
    if not raw_sql:
        return ""
    sql = str(raw_sql).strip()
    sql = re.sub(r"^```(?:sql|clickhouse)?\s*", "", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\s*```$", "", sql)
    return sql.strip()


def dataframe_to_json_records(df) -> list[dict]:
    """Convert database rows to JSON-native records for SSE and artifact storage."""
    if df is None:
        return []
    return json.loads(df.to_json(orient="records", date_format="iso"))


def build_empty_result_presentation() -> dict:
    """Return the deterministic presentation used when SQL returns no rows."""
    return {
        "title": "未查询到数据",
        "message": "本次查询未找到符合条件的数据。",
        "chart_suggestion": "table",
        "suggestions": [],
    }


def _replace_simple_function(sql: str, mysql_name: str, clickhouse_name: str) -> str:
    return re.sub(rf'\b{mysql_name}\s*\(', f'{clickhouse_name}(', sql, flags=re.IGNORECASE)


def _split_clickhouse_tail(sql: str) -> tuple[str, str, str]:
    """Split ClickHouse SQL into body, SETTINGS tail, FORMAT tail."""
    body = sql.strip().rstrip(";").rstrip()
    format_tail = ""
    settings_tail = ""

    format_match = re.search(r"\s+(FORMAT\s+[A-Za-z0-9_]+)\s*$", body, flags=re.IGNORECASE)
    if format_match:
        format_tail = format_match.group(1).strip()
        body = body[:format_match.start()].rstrip()

    settings_match = re.search(r"\s+(SETTINGS\s+.+?)\s*$", body, flags=re.IGNORECASE | re.DOTALL)
    if settings_match:
        settings_tail = settings_match.group(1).strip()
        body = body[:settings_match.start()].rstrip()

    return body, settings_tail, format_tail


def _join_clickhouse_tail(body: str, settings_tail: str = "", format_tail: str = "") -> str:
    parts = [body.strip()]
    if settings_tail:
        parts.append(settings_tail.strip())
    if format_tail:
        parts.append(format_tail.strip())
    return "\n".join(parts).strip()


def _quote_clickhouse_identifier(identifier: str) -> str:
    return f"`{str(identifier).replace('`', '``')}`"


def _quote_clickhouse_non_ascii_aliases(sql: str) -> str:
    """
    Quote non-ASCII aliases for ClickHouse.

    LLMs often emit aliases such as `AS 本月注册会员总数`. ClickHouse treats an
    unquoted Chinese alias as an invalid token, so quote these aliases before
    the final EXPLAIN/execute step.
    """
    if not sql:
        return sql

    alias_pattern = re.compile(
        r"(\bAS\s+)(?![`\"])([^\s,;()]+)(?=\s*(?:,|\bFROM\b|\bSETTINGS\b|\bFORMAT\b|$))",
        flags=re.IGNORECASE,
    )

    def repl(match):
        prefix, alias = match.group(1), match.group(2)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", alias):
            return match.group(0)
        return prefix + _quote_clickhouse_identifier(alias)

    return alias_pattern.sub(repl, sql)


def fix_clickhouse_sql(sql: str) -> str:
    """
    ClickHouse SQL 预执行修正：修复 LLM 常见的 MySQL 惯性写法。

    仅做常见且语义基本等价的转换，并规整 SETTINGS / FORMAT 的顺序。

    Args:
        sql: 原始 SQL 语句

    Returns:
        str: 修正后的 SQL
    """
    if not sql:
        return sql

    body, settings_tail, format_tail = _split_clickhouse_tail(sql)
    fixed = body

    fixed = _replace_simple_function(fixed, "IFNULL", "ifNull")
    fixed = _replace_simple_function(fixed, "CURDATE", "today")
    fixed = _replace_simple_function(fixed, "YEAR", "toYear")
    fixed = _replace_simple_function(fixed, "MONTH", "toMonth")
    fixed = _replace_simple_function(fixed, "REPLACE", "replaceAll")
    fixed = _replace_simple_function(fixed, "CONCAT", "concat")

    fixed = re.sub(r"\bNOW\s*\(\s*\)", "now()", fixed, flags=re.IGNORECASE)

    # DATE_SUB(col, INTERVAL 7 DAY) -> subtractDays(col, 7)
    fixed = re.sub(
        r"\bDATE_SUB\s*\(\s*([^,()]+(?:\([^)]*\))?)\s*,\s*INTERVAL\s+(\d+)\s+DAY\s*\)",
        r"subtractDays(\1, \2)",
        fixed,
        flags=re.IGNORECASE,
    )
    fixed = re.sub(
        r"\bDATE_SUB\s*\(\s*([^,()]+(?:\([^)]*\))?)\s*,\s*INTERVAL\s+(\d+)\s+MONTH\s*\)",
        r"subtractMonths(\1, \2)",
        fixed,
        flags=re.IGNORECASE,
    )

    # DATEDIFF(end, start) -> dateDiff('day', start, end)
    fixed = re.sub(
        r"\bDATEDIFF\s*\(\s*([^,]+?)\s*,\s*([^)]+?)\s*\)",
        r"dateDiff('day', \2, \1)",
        fixed,
        flags=re.IGNORECASE,
    )

    fixed = re.sub(
        r"\bGROUP_CONCAT\s*\(\s*(.+?)\s+SEPARATOR\s+('.*?'|\".*?\")\s*\)",
        r"arrayStringConcat(groupArray(\1), \2)",
        fixed,
        flags=re.IGNORECASE | re.DOTALL,
    )
    fixed = re.sub(r"\bCAST\s*\((.+?)\s+AS\s+SIGNED\s*\)", r"toInt64(\1)", fixed, flags=re.IGNORECASE | re.DOTALL)
    fixed = re.sub(r"\bCAST\s*\((.+?)\s+AS\s+CHAR\s*\)", r"toString(\1)", fixed, flags=re.IGNORECASE | re.DOTALL)
    fixed = re.sub(
        r"\bCAST\s*\((.+?)\s+AS\s+DECIMAL(?:\s*\(\s*\d+\s*,\s*(\d+)\s*\))?\s*\)",
        lambda m: f"toDecimal64({m.group(1)}, {m.group(2) or '2'})",
        fixed,
        flags=re.IGNORECASE | re.DOTALL,
    )
    fixed = _quote_clickhouse_non_ascii_aliases(fixed)

    upper = fixed.upper()
    has_join = bool(re.search(r'\bJOIN\b', upper))
    if has_join and not settings_tail:
        settings_tail = "SETTINGS distributed_product_mode = 'allow'"

    return _join_clickhouse_tail(fixed, settings_tail, format_tail)


def _select_review_ddl(sql: str, ddl: str | None) -> str:
    """Keep only DDL blocks for physical tables referenced by the reviewed SQL."""
    if not ddl:
        return ""
    sql_tables = extract_sql_table_names(sql)
    if not sql_tables:
        return ddl

    selected = []
    for block in re.split(r"\n(?=CREATE\s+(?:TEMPORARY\s+)?TABLE\b)", ddl, flags=re.IGNORECASE):
        if extract_table_names_from_ddl(block) & sql_tables:
            selected.append(block.strip())
    return "\n\n".join(selected) if selected else ddl


def review_sql_syntax_with_llm(
    client: OpenAI,
    model: str,
    sql: str,
    dialect: str = "mysql",
    ddl: str | None = None,
    question: str = "",
    matched_rules: list[str] | None = None,
    token_usage_tracker: dict | None = None,
    timeout_sec: float | None = None,
) -> dict:
    """
    由 LLM 审查已通过技术校验的最终 SQL。

    技术语法由 sqlglot/真实数据库校验负责；本阶段聚焦用户问题、
    业务规则、表字段和统计口径是否一致。返回结构化的审查结果：
    - passed: 是否通过审查
    - sql: 修正后的 SQL（或原 SQL）
    - reason: 审查意见

    Args:
        client: OpenAI 客户端
        model: LLM 模型名
        sql: 待审查的 SQL
        dialect: 数据库方言

    Returns:
        dict: {"passed": bool, "sql": str, "reason": str}
    """
    review_ddl = _select_review_ddl(sql, ddl)
    ddl_section = f"\n【SQL 实际引用表的结构】\n{review_ddl}\n" if review_ddl else ""
    rules = [str(rule).strip() for rule in (matched_rules or []) if str(rule).strip()]
    rules_section = (
        "\n【必须遵守的业务规则】\n"
        + "\n".join(f"{idx}. {rule}" for idx, rule in enumerate(rules[:3], start=1))
        + "\n"
        if rules else ""
    )
    review_prompt = f"""
        你是资深数据口径审查专家。以下 SQL 已通过本地解析和真实数据库方言校验。
        请核对它是否完整、准确地回答用户问题并遵守业务规则。

        要求：
        1. 检查表和字段选择、统计指标、分组维度、去重口径、过滤条件、时间范围和 JOIN 关系。
        2. 用户明确要求的每个指标都必须返回，不得为了图表展示删除指标。
        3. 不得删除或放宽 CustomerId 等租户隔离条件。
        4. 如果能在不改变用户意图的前提下修正，返回修正后 SQL 并设 passed=true。
        5. 如果缺少关键业务定义或无法确保口径正确，设 passed=false，不要猜测。
        6. 最终只输出 JSON，不要输出任何解释性文字。

        输出格式：
        {{
        "passed": true/false,
        "sql": "修正后的SQL或原SQL",
        "reason": "简短原因",
        "checks": {{
          "answers_question": true/false,
          "tables_correct": true/false,
          "metrics_correct": true/false,
          "dimensions_correct": true/false,
          "filters_correct": true/false,
          "time_range_correct": true/false,
          "tenant_isolation_preserved": true/false
        }}
        }}

        【用户问题】
        {question}
        {rules_section}
        {ddl_section}
        方言：{dialect}
        【待审查的最终 SQL】
        {sql}
    """

    try:
        request_kwargs = {
            "model": model,
            "messages": [{"role": "user", "content": review_prompt}],
            "temperature": 0,
        }
        if timeout_sec is not None:
            request_kwargs["timeout"] = max(0.05, float(timeout_sec))
        resp = create_chat_completion_with_wall_timeout(client, request_kwargs, timeout_sec)
        content = (resp.choices[0].message.content or "").strip()
        call_usage = extract_llm_token_usage(resp, review_prompt, content, model)
        if token_usage_tracker is not None:
            add_token_usage(token_usage_tracker, call_usage)
        json_match = re.search(r'\{.*\}', content, re.DOTALL)
        if not json_match:
            return {"passed": False, "sql": sql, "reason": "语法审查返回非 JSON", "token_usage": call_usage}

        payload = json.loads(json_match.group())
        reviewed_sql = strip_sql_fence(payload.get("sql") or sql)
        if not reviewed_sql:
            reviewed_sql = sql

        passed = payload.get("passed", False)
        if isinstance(passed, str):
            passed = passed.strip().lower() in ["true", "1", "yes", "ok"]

        reason = str(payload.get("reason") or "")

        checks = payload.get("checks") if isinstance(payload.get("checks"), dict) else {}
        return {"passed": bool(passed), "sql": reviewed_sql, "reason": reason, "checks": checks, "token_usage": call_usage}
    except Exception as e:
        return {"passed": False, "sql": sql, "reason": f"语义审查异常: {str(e)}", "checks": {}}


def build_business_logic_plan(question: str, sql: str | None, dialect: str = "") -> dict:
    """Create a safe, business-facing explanation from a validated SQL AST.

    This deliberately exposes query *operations*, never physical table names,
    field names, SQL text, or LLM reasoning.  It is therefore suitable for the
    standard user SSE payload.
    """
    steps = [{"id": "scope", "label": "分析目标", "detail": (question or "当前问题").strip()[:240]}]
    if not sql:
        return {"version": 1, "summary": "根据问题获取业务数据", "steps": steps}

    try:
        tree = sqlglot.parse_one(sql, read=dialect or None)
        has_where = tree.find(exp.Where) is not None
        has_group = tree.find(exp.Group) is not None
        joins = list(tree.find_all(exp.Join))
        aggregates = []
        for kind, label in ((exp.Count, "计数"), (exp.Sum, "求和"), (exp.Avg, "平均值"), (exp.Min, "最小值"), (exp.Max, "最大值")):
            if list(tree.find_all(kind)):
                aggregates.append(label)
        if has_where:
            steps.append({"id": "filter", "label": "筛选范围", "detail": "已应用查询条件和权限范围"})
        if joins:
            steps.append({"id": "join", "label": "业务关联", "detail": f"已按业务关系关联 {len(joins)} 组数据"})
        if aggregates:
            steps.append({"id": "aggregate", "label": "指标计算", "detail": "、".join(aggregates) + "等汇总计算"})
        if has_group:
            steps.append({"id": "group", "label": "维度汇总", "detail": "按请求的业务维度进行分组"})
        if tree.find(exp.Order) is not None:
            steps.append({"id": "sort", "label": "结果排序", "detail": "已按查询要求排序"})
        if tree.find(exp.Limit) is not None:
            steps.append({"id": "limit", "label": "展示保护", "detail": "结果按安全上限展示"})
    except Exception:
        # SQL was already handled by the execution pipeline; explanation must
        # never become a new failure reason.
        steps.append({"id": "query", "label": "数据处理", "detail": "已按已校验的业务查询逻辑处理"})
    return {"version": 1, "summary": "已将问题转换为经过校验的业务取数步骤", "steps": steps}


def build_result_verification(data: list | None, sql: str | None, max_limit: int | None = None) -> dict:
    """Return only checks that have actually happened; do not imply source reconciliation."""
    row_count = len(data or [])
    truncated = bool(max_limit and row_count >= int(max_limit))
    checks = [
        {"id": "technical", "label": "技术校验", "status": "passed", "detail": "查询已通过安全和数据库方言校验"},
        {"id": "execution", "label": "执行状态", "status": "passed", "detail": f"已成功返回 {row_count} 条结果"},
    ]
    if truncated:
        checks.append({"id": "truncation", "label": "展示完整性", "status": "warning", "detail": f"结果达到单次展示上限 {max_limit} 条，页面可能不是全量数据"})
    else:
        checks.append({"id": "truncation", "label": "展示完整性", "status": "passed", "detail": "结果未触发单次展示上限"})
    return {"version": 1, "row_count": row_count, "is_truncated": truncated, "checks": checks}


def build_evidence_summary(
    *,
    row_count: int,
    is_truncated: bool,
    elapsed_time: float,
    sources: list | None = None,
) -> dict:
    """Build the compact 数据凭证 payload shown under every delivered result.

    Mirrors what the frontend EvidenceSummary renders: row count, whether the
    result hit the single-shot display limit, query wall-clock time, and the
    confirmed source list (triple intersection RAG ∩ LLM ∩ SQL).
    """
    return {
        "row_count": int(row_count or 0),
        "is_truncated": bool(is_truncated),
        "elapsed_time": round(float(elapsed_time or 0), 2),
        "sources": [str(s) for s in (sources or []) if s is not None and str(s).strip()][:5],
    }


def repair_sql_with_validation_error(
    client: OpenAI,
    model: str,
    sql: str,
    dialect: str,
    validation_error: str,
    original_question: str = "",
    ddl: str | None = None,
    matched_rules: list[str] | None = None,
    token_usage_tracker: dict | None = None,
    timeout_sec: float | None = None,
) -> dict:
    """
    Ask the LLM to repair a SQL statement using the real database validation error.

    This is intentionally generic: database/parser errors are fed back to the
    model, while code only enforces output shape and safety checks later.
    """
    repair_ddl = _select_review_ddl(sql, ddl)
    ddl_section = f"\n【SQL 引用表的精准结构】\n{repair_ddl}\n" if repair_ddl else ""
    rules = [str(rule).strip() for rule in (matched_rules or []) if str(rule).strip()]
    rules_section = (
        "\n【必须保持的业务规则】\n"
        + "\n".join(f"{idx}. {rule}" for idx, rule in enumerate(rules[:3], start=1))
        + "\n"
        if rules else ""
    )
    repair_prompt = f"""
        你是资深 {dialect} SQL 修复专家。下面这条 SQL 已经生成完成，但真实数据库语法校验失败。

        请根据【数据库错误】只修复 SQL 语法/方言/别名/函数/括号/SETTINGS 等问题。
        严格要求：
        1. 不要改变业务语义、过滤条件、统计口径和时间范围。
        2. 不要删除已有的租户隔离条件（如 CustomerId 条件）。
        3. 只输出 JSON，不要输出解释性文字。
        4. JSON 中 sql 必须是一条可直接执行的 SELECT/WITH 查询。

        输出格式：
        {{
          "repaired": true/false,
          "sql": "修复后的SQL；如果无法修复则返回原SQL",
          "reason": "简短说明"
        }}

        用户问题：
        {original_question}
        {rules_section}
        {ddl_section}

        方言：
        {dialect}

        数据库错误：
        {validation_error}

        待修复 SQL：
        {sql}
    """

    try:
        request_kwargs = {
            "model": model,
            "messages": [{"role": "user", "content": repair_prompt}],
            "temperature": 0,
        }
        if timeout_sec is not None:
            request_kwargs["timeout"] = max(0.05, float(timeout_sec))
        resp = create_chat_completion_with_wall_timeout(client, request_kwargs, timeout_sec)
        content = (resp.choices[0].message.content or "").strip()
        call_usage = extract_llm_token_usage(resp, repair_prompt, content, model)
        if token_usage_tracker is not None:
            add_token_usage(token_usage_tracker, call_usage)
        json_match = re.search(r'\{.*\}', content, re.DOTALL)
        if not json_match:
            return {"repaired": False, "sql": sql, "reason": "SQL 修复返回非 JSON", "token_usage": call_usage}

        payload = json.loads(json_match.group())
        repaired_sql = strip_sql_fence(payload.get("sql") or sql)
        if not repaired_sql:
            repaired_sql = sql
        repaired = payload.get("repaired", False)
        if isinstance(repaired, str):
            repaired = repaired.strip().lower() in ["true", "1", "yes", "ok"]
        return {
            "repaired": bool(repaired),
            "sql": repaired_sql,
            "reason": str(payload.get("reason") or ""),
            "token_usage": call_usage,
        }
    except Exception as e:
        return {"repaired": False, "sql": sql, "reason": f"SQL 修复异常: {str(e)}"}


def validate_final_sql_before_execution(tenant_vn, sql: str, dialect: str, timeout_sec: float = 10) -> tuple[bool, str]:
    """
    对最终将执行的 SQL 做本地解析与轻量真实方言校验。

    这里校验已完成租户注入、ClickHouse 修正和 LIMIT 注入的 SQL。
    只有技术校验通过后才进入最终 LLM 语义审查；审查若改写 SQL，
    调用方会再次执行本校验。
    """
    dialect_name = (dialect or "").lower()
    parse_sql = sql
    if dialect_name == "clickhouse":
        parse_sql, _, _ = _split_clickhouse_tail(sql)

    try:
        sqlglot.parse_one(parse_sql, read=dialect)
    except Exception as e:
        return False, f"最终 SQL 本地语法解析失败: {str(e)}"

    if dialect_name != "clickhouse":
        return True, ""

    try:
        explain_sql = f"EXPLAIN SYNTAX {sql}"
        execute_sql_with_timeout(
            tenant_vn,
            explain_sql,
            min(float(timeout_sec or 10), 10.0),
            SQL_EXECUTOR,
        )
        return True, ""
    except concurrent.futures.TimeoutError:
        return False, "ClickHouse EXPLAIN SYNTAX 校验超时"
    except Exception as e:
        return False, f"ClickHouse EXPLAIN SYNTAX 校验失败: {str(e)}"


MISSING_SCHEMA_ERROR_PATTERNS = [
    r"unknown\s+table",
    r"table\s+.*(?:doesn'?t|does\s+not)\s+exist",
    r"unknown\s+column",
    r"missing\s+columns?",
    r"identifier\s+.*(?:not\s+found|cannot\s+be\s+resolved)",
    r"cannot\s+resolve",
]


def _looks_like_missing_schema_error(error_text: str) -> bool:
    """Return True when a DB error is likely caused by missing table/column context."""
    normalized = error_text or ""
    return any(re.search(pattern, normalized, flags=re.IGNORECASE | re.DOTALL) for pattern in MISSING_SCHEMA_ERROR_PATTERNS)


def _extract_missing_schema_identifiers(error_text: str) -> set[str]:
    """Best-effort extraction of table/column identifiers from DB error messages."""
    if not error_text:
        return set()

    identifiers = set()
    patterns = [
        r"Unknown table(?: expression identifier)?\s+[`'\"]?([A-Za-z_][A-Za-z0-9_]*)[`'\"]?",
        r"Table\s+[`'\"]?([A-Za-z_][A-Za-z0-9_]*)[`'\"]?\s+(?:doesn'?t|does not)\s+exist",
        r"Unknown column\s+[`'\"]?([A-Za-z_][A-Za-z0-9_]*)[`'\"]?",
        r"Missing columns?:\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?",
        r"Identifier\s+[`'\"]?([A-Za-z_][A-Za-z0-9_]*)[`'\"]?",
        r"Cannot resolve\s+[`'\"]?([A-Za-z_][A-Za-z0-9_]*)[`'\"]?",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, error_text, flags=re.IGNORECASE):
            value = (match.group(1) or "").strip()
            if value:
                identifiers.add(value.lower())
    return identifiers


def _ddl_contains_identifier(ddl_text: str, identifier: str) -> bool:
    if not ddl_text or not identifier:
        return False
    return bool(re.search(rf"\b{re.escape(identifier)}\b", ddl_text, flags=re.IGNORECASE))


def _build_precise_ddl_supplement(
    tenant_vn,
    sql: str,
    error_text: str,
    current_ddl: str | None = None,
    max_items: int = 5,
) -> str:
    """
    Build a small DDL supplement for missing table/column errors.

    This intentionally avoids injecting the full schema. It first includes DDL
    for tables already referenced by the failed SQL, then DDLs matching
    identifiers from the DB error, capped to a small number of tables.
    """
    if not _looks_like_missing_schema_error(error_text):
        return ""

    ddl_corpus = _load_ddl_docs_from_training_data(tenant_vn)
    if not ddl_corpus:
        return ""

    current_tables = extract_table_names_from_ddl(current_ddl or "")
    sql_tables = extract_sql_table_names(sql or "")
    identifiers = _extract_missing_schema_identifiers(error_text)
    wanted = {x.lower() for x in (sql_tables | identifiers) if x}

    selected = []
    selected_tables = set()

    def add_ddl(ddl_text: str):
        raw = (ddl_text or "").strip()
        if not raw or len(selected) >= max_items:
            return
        table_names = extract_table_names_from_ddl(raw)
        dedupe_key = tuple(sorted(table_names)) or (raw[:120],)
        if dedupe_key in selected_tables:
            return
        if table_names and table_names.issubset(current_tables):
            return
        selected_tables.add(dedupe_key)
        selected.append(raw)

    # 1. Exact table-name matches from the failed SQL or the DB error.
    for ddl_text in ddl_corpus:
        table_names = extract_table_names_from_ddl(ddl_text)
        if table_names & wanted:
            add_ddl(ddl_text)

    # 2. Column/identifier matches, useful for Unknown column/Missing columns.
    if len(selected) < max_items and identifiers:
        for ddl_text in ddl_corpus:
            if any(_ddl_contains_identifier(ddl_text, ident) for ident in identifiers):
                add_ddl(ddl_text)
                if len(selected) >= max_items:
                    break

    if not selected:
        return ""

    return (
        "\n\n【执行错误后的精准补充表结构】\n"
        "以下 DDL 是根据上一轮数据库报错中的缺表/缺字段信息从知识库精确补充的，"
        "只可使用这些 DDL 中真实存在的表名和字段名修复 SQL，禁止猜表或猜字段。\n"
        + "\n\n".join(selected)
    )


def extract_rule_table_constraints(docs: list[str]) -> tuple[set[str], set[str]]:
    """Extract positive and negative physical-table constraints from rule clauses."""
    required_tables = set()
    forbidden_tables = set()
    table_token_pattern = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`|([A-Za-z_][A-Za-z0-9_]*)\s*表")
    positive_markers = re.compile(r"(必须|只能|务必|一律|仅可|应当|需要)")
    negative_markers = re.compile(r"(严禁|禁止|不得|不能|不可|避免)")

    for raw_doc in docs or []:
        for clause in re.split(r"[，,;；。\n]", str(raw_doc or "")):
            table_matches = list(table_token_pattern.finditer(clause))
            if not table_matches:
                continue
            markers = [
                (match.start(), "forbidden") for match in negative_markers.finditer(clause)
            ] + [
                (match.start(), "required") for match in positive_markers.finditer(clause)
            ]
            if not markers:
                continue

            for table_match in table_matches:
                table_name = (table_match.group(1) or table_match.group(2) or "").strip().lower()
                if not re.match(r"^[a-z_][a-z0-9_]*$", table_name):
                    continue
                preceding = [item for item in markers if item[0] <= table_match.start()]
                marker = max(preceding, default=min(markers, key=lambda item: abs(item[0] - table_match.start())))
                if marker[1] == "forbidden":
                    forbidden_tables.add(table_name)
                    required_tables.discard(table_name)
                elif table_name not in forbidden_tables:
                    required_tables.add(table_name)

    return required_tables, forbidden_tables


def extract_forced_table_candidates(docs: list[str]) -> set[str]:
    """
    从命中的业务规则文档中提取强约束的表名候选。

    仅返回"必须/只能/务必/仅可"等正向约束中的物理表名。
    "严禁/禁止/不得"等负向约束由 extract_rule_table_constraints
    单独返回，不会被误当成必须表。

    这些表名将用于后续的 forced_table_candidates 校验：
    AI 生成的 SQL 必须使用这些表，否则触发重试。

    Args:
        docs: 业务规则文档列表

    Returns:
        set[str]: 强制表名集合（小写）
    """
    required_tables, _ = extract_rule_table_constraints(docs)
    return required_tables


def extract_rule_referenced_tables(docs: list[str], max_docs: int = 8) -> set[str]:
    """
    Extract physical table names mentioned by matched business rules.

    Business rules often encode the missing semantic bridge ("this metric must
    use table X").  These table names should be used to supplement DDL retrieval
    even when vector similarity misses the table because comments are sparse.
    """
    if not docs:
        return set()

    tables = set()
    table_token_pattern = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`|([A-Za-z_][A-Za-z0-9_]*)\s*表")
    for raw_doc in (docs or [])[:max_docs]:
        doc = (raw_doc or "").strip()
        if not doc:
            continue
        for match in table_token_pattern.finditer(doc):
            table_name = (match.group(1) or match.group(2) or "").strip()
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table_name):
                tables.add(table_name.lower())
    return tables


def extract_sql_table_names(sql: str) -> set[str]:
    """
    从 SQL 语句中提取所有引用的表名（不含别名）。

    优先使用 sqlglot AST 提取（精确），解析失败时降级为
    FROM/JOIN 正则兜底提取。

    Args:
        sql: SQL 语句

    Returns:
        set[str]: 小写表名集合
    """
    names = set()
    if not sql:
        return names

    try:
        expression = sqlglot.parse_one(sql)
        for table_exp in expression.find_all(exp.Table):
            table_name = (table_exp.name or "").strip()
            if table_name:
                names.add(table_name.lower())
        if names:
            return names
    except Exception:
        pass

    # AST 解析失败时降级：使用 FROM/JOIN 正则兜底提取
    for m in re.finditer(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)", sql, flags=re.IGNORECASE):
        table_name = (m.group(1) or "").strip()
        if table_name:
            names.add(table_name.lower())
    return names


# =====================================================================
# 共享 SQL 生成管线 — 供 ask_database 和复杂管线共同调用
# =====================================================================

def run_sql_generation_pipeline(
    question: str,
    full_prompt: str,
    tenant_vn,
    llm_client: OpenAI,
    llm_model: str,
    dialect: str,
    isolation_customer_id: str | None = None,
    temperature: float = 0.1,
    max_rounds: int = 3,
    max_limit: int = 500,
    timeout_sec: float = 30,
    enable_isolation_injection: bool = True,
    pre_generated_sql: str | None = None,
    forced_table_candidates: set | None = None,
    forbidden_table_candidates: set | None = None,
    ddl: str | None = None,
    matched_rules: list[str] | None = None,
    enable_llm_review: bool = True,
    can_stream_sql_draft: bool = False,
    on_progress=None,
    cancellation_scope: str | None = None,
    cancellation_probe=None,
    llm_timeout_sec: float | None = None,
    deadline_monotonic: float | None = None,
) -> dict:
    """
    核心 SQL 生成管线：多轮 LLM 调用 → think 标签提取 → SQL 提取
    → 安全检查 → 规则表名校验 → 隔离注入 → 真实方言校验 → LLM 审查 → 执行。

    每轮流程：
    1. LLM 调用（首轮可用缓存 SQL）
    2. 提取 <think> 标签内容（深度思考过程）
    3. 提取 SQL 代码块
    4. 伪 SQL 检测（CLARIFY / CHAT / ERROR）
    5. 基本格式检查（必须以 SELECT/WITH 开头）
    6. 安全关键字检查和规则表名强校验
    7. AST 租户隔离注入与方言修正
    8. sqlglot + 真实数据库方言校验，失败时定向修复
    9. 仅对技术校验通过的最终 SQL 进行 LLM 审查
    10. LLM 改写后重新做安全与方言校验
    11. SQL 执行（带超时控制）

    最多重试 max_rounds 轮，全部失败则返回错误信息。

    Args:
        question: 用户自然语言问题
        full_prompt: 完整的 LLM prompt（含 DDL + 规则 + 指令）
        tenant_vn: Vanna 实例
        llm_client: OpenAI 客户端
        llm_model: LLM 模型名
        dialect: 数据库方言
        isolation_customer_id: 租户隔离的 CustomerId 值
        temperature: LLM 采样温度
        max_rounds: 最大重试轮数
        max_limit: SQL 最大返回行数
        timeout_sec: SQL 执行超时（秒）
        enable_isolation_injection: 是否启用 AST 隔离注入
        pre_generated_sql: 缓存的 SQL（首轮直接使用）
        forced_table_candidates: 强制表名集合（规则表名校验用）

    Returns:
        dict: {
            "sql": str | None,
            "data": list[dict] | None,
            "chart_suggestion": str,
            "thought_process": str,
            "error": str | None,
            "token_usage": {
                "user": int,        # 用户气泡文本 token
                "ai": int,          # LLM completion token 总量
                "prompt": int,      # LLM prompt token 总量
                "completion": int,  # LLM completion token 总量
                "total": int,       # LLM prompt + completion token 总量
                "estimated": bool,  # provider 未返回 usage 时是否使用 tiktoken 估算
            },
            "is_pseudo_sql": bool,
            "pseudo_message": str | None,
        }
    """
    thought_process = ""
    clean_sql = pre_generated_sql
    safe_sql = None
    df = None
    last_failure_reason = ""
    _p = on_progress or (lambda stage, msg, detail=None: None)
    timings = []
    token_usage = new_token_usage()
    pipeline_started_monotonic = time.monotonic()

    def pipeline_log(event: str, level: str = "info", **detail):
        now = time.monotonic()
        getattr(logger, level)(
            event,
            analysis_run_id=cancellation_scope,
            model=llm_model,
            dialect=dialect,
            total_elapsed_ms=round((now - pipeline_started_monotonic) * 1000),
            remaining_ms=(
                round(max(0.0, deadline_monotonic - now) * 1000)
                if deadline_monotonic is not None else None
            ),
            **detail,
        )

    pipeline_log(
        "sql_pipeline_started",
        prompt_chars=len(full_prompt or ""),
        ddl_chars=len(ddl or ""),
        matched_rule_count=len(matched_rules or []),
        max_rounds=max_rounds,
        llm_review_enabled=enable_llm_review,
    )

    def raise_if_cancelled():
        if cancellation_probe is not None and cancellation_probe():
            raise ExecutionCancelledError("分析步骤已取消或超时")
        if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
            raise ExecutionCancelledError("SQL 生成管线已达到运行时限")

    def remaining_llm_timeout() -> float | None:
        """Return the smaller of request timeout and current stage budget."""
        raise_if_cancelled()
        limits = []
        if llm_timeout_sec is not None:
            limits.append(max(0.05, float(llm_timeout_sec)))
        if deadline_monotonic is not None:
            limits.append(max(0.05, deadline_monotonic - time.monotonic()))
        return min(limits) if limits else None

    def record_timing(stage: str, start_time: float, **detail):
        timings.append({
            "stage": stage,
            "elapsed_ms": _elapsed_ms(start_time),
            **detail,
        })

    isolation_eligible_tables = None
    _ddl_source = ddl or full_prompt or ""
    if enable_isolation_injection and isolation_customer_id and "CREATE TABLE" in _ddl_source.upper():
        isolation_eligible_tables = extract_tables_with_column_from_ddl(_ddl_source)
    precise_ddl_supplement = ""

    def merge_precise_ddl_supplement(supplement: str):
        nonlocal precise_ddl_supplement, isolation_eligible_tables
        precise_ddl_supplement += supplement
        if enable_isolation_injection and isolation_customer_id:
            if isolation_eligible_tables is None:
                isolation_eligible_tables = set()
            isolation_eligible_tables.update(extract_tables_with_column_from_ddl(supplement))

    def prepare_candidate_sql(candidate_sql: str, round_no: int, source: str) -> tuple[str | None, str]:
        """Apply every safety and dialect transformation before DB validation."""
        prepared_sql = strip_sql_fence(candidate_sql or "")
        sql_for_check = re.sub(r'--.*?\n|/\*.*?\*/', '', prepared_sql, flags=re.DOTALL).strip()
        if not re.match(r'^(SELECT|WITH)\b', sql_for_check, re.IGNORECASE):
            return None, f"第 {round_no} 轮{source}的 SQL 不是可执行的 SELECT/WITH 查询"

        if not tenant_vn.is_sql_safe(prepared_sql):
            return None, f"第 {round_no} 轮{source}的 SQL 触发安全规则（包含危险关键词）"

        if forced_table_candidates:
            sql_tables = extract_sql_table_names(prepared_sql)
            if sql_tables and forced_table_candidates.isdisjoint(sql_tables):
                return None, (
                    f"第 {round_no} 轮{source}违反业务规则：SQL 使用表 {sorted(sql_tables)}，"
                    f"但命中规则要求优先使用 {sorted(forced_table_candidates)}"
                )

        if forbidden_table_candidates:
            sql_tables = extract_sql_table_names(prepared_sql)
            forbidden_hits = sql_tables & forbidden_table_candidates
            if forbidden_hits:
                return None, (
                    f"第 {round_no} 轮{source}违反业务规则："
                    f"SQL 使用了明确禁止的表 {sorted(forbidden_hits)}"
                )

        if enable_isolation_injection and isolation_customer_id:
            fixed_sql = auto_inject_tenant_isolation(
                prepared_sql,
                str(isolation_customer_id),
                dialect=dialect,
                eligible_tables=isolation_eligible_tables,
            )
            if fixed_sql and (str(isolation_customer_id) in fixed_sql or isolation_eligible_tables == set()):
                prepared_sql = fixed_sql
            else:
                return None, f"第 {round_no} 轮{source}存在越权风险：隔离注入失败，已物理拦截。"

        if (dialect or "").lower() == "clickhouse":
            prepared_sql = fix_clickhouse_sql(prepared_sql)

        return enforce_sql_limit(prepared_sql, max_limit=max_limit, dialect=dialect), ""

    for round_no in range(1, max_rounds + 1):
        raise_if_cancelled()
        if last_failure_reason:
            _p("generating_sql", f"第 {round_no - 1} 轮校验未通过：{str(last_failure_reason)[:120]}；正在修复重试（第 {round_no}/{max_rounds} 轮）…")
        else:
            _p("generating_sql", f"正在进行第 {round_no}/{max_rounds} 轮 SQL 生成与校验…")
        # 构建重试提示：告知 LLM 上一轮失败的具体原因
        round_hint = ""
        if last_failure_reason:
            round_hint = (
                "\n\n【上一轮失败原因（请据此修复 SQL）】\n"
                f"{last_failure_reason}\n"
                "请输出一条可直接执行的 SQL，同时保持原有的输出格式（含 <think> 标签）。"
            )

        if clean_sql and pre_generated_sql:
            # 缓存命中：直接使用缓存 SQL（仅首轮有效，失败后走 LLM 生成）
            _p("generating_sql", "已命中经过验证的 SQL 缓存，准备直接校验执行…")
            raw_sql = clean_sql
            clean_sql = None
            pre_generated_sql = None
        else:
            task_query = full_prompt + precise_ddl_supplement + round_hint
            llm_start = None
            try:
                llm_start = time.time()
                request_kwargs = {
                    "model": llm_model,
                    "messages": [{"role": "user", "content": task_query}],
                    "temperature": temperature,
                }
                request_timeout = remaining_llm_timeout()
                if request_timeout is not None:
                    request_kwargs["timeout"] = request_timeout
                pipeline_log(
                    "sql_pipeline_llm_generate_started",
                    round=round_no,
                    prompt_chars=len(task_query or ""),
                    request_timeout_sec=(
                        round(request_timeout, 3) if request_timeout is not None else None
                    ),
                )
                resp = create_chat_completion_with_wall_timeout(
                    llm_client,
                    request_kwargs,
                    request_timeout,
                )
                raise_if_cancelled()
                record_timing(
                    "pipeline.llm_generate_sql",
                    llm_start,
                    round=round_no,
                    prompt_chars=len(task_query or ""),
                )
                raw_response = resp.choices[0].message.content
                pipeline_log(
                    "sql_pipeline_llm_generate_finished",
                    round=round_no,
                    elapsed_ms=_elapsed_ms(llm_start),
                    response_chars=len(raw_response or ""),
                )
                add_token_usage(
                    token_usage,
                    extract_llm_token_usage(resp, task_query, raw_response, llm_model),
                )

                # 1. 提取 <think> 标签（深度思考过程）
                thought_match = re.search(r'<think>(.*?)</think>', raw_response, re.DOTALL | re.IGNORECASE)
                if thought_match:
                    new_thought = thought_match.group(1).strip()
                    if new_thought:
                        thought_process = (
                            thought_process + f"\n\n[第 {round_no} 轮纠错思考]:\n{new_thought}"
                            if thought_process else new_thought
                        )

                # 2. 剥离 <think> 标签，仅保留 SQL 部分
                sql_content = re.sub(r'(?:/\*\s*)?<think>.*?</think>(?:\s*\*/)?', '', raw_response, flags=re.DOTALL | re.IGNORECASE)

                # 3. 提取 SQL 代码块
                sql_match = re.search(r'```[a-zA-Z]*\n(.*?)```', sql_content, re.DOTALL)
                if sql_match:
                    raw_sql = sql_match.group(1).strip()
                else:
                    raw_sql = sql_content.replace('```', '').strip()

            except ExecutionCancelledError:
                raise
            except Exception as e:
                if llm_start is not None:
                    record_timing("pipeline.llm_generate_sql_failed", llm_start, round=round_no)
                pipeline_log(
                    "sql_pipeline_llm_generate_failed",
                    level="warning",
                    round=round_no,
                    elapsed_ms=_elapsed_ms(llm_start) if llm_start is not None else None,
                    error_type=type(e).__name__,
                    error=str(e)[:500],
                )
                last_failure_reason = f"大模型 API 请求失败: {str(e)}"
                _p("generating_sql", last_failure_reason)
                continue

        # ---- 伪 SQL 检测 ----
        # LLM 可能生成 CLARIFY/CHAT/ERROR 伪 SQL 表示无法生成/需要澄清
        if "CLARIFY:" in raw_sql or "CHAT:" in raw_sql or "ERROR:" in raw_sql:
            if "ERROR:" in raw_sql:
                match = re.search(r"ERROR:\s*(.*?)('|\"|$)", raw_sql)
                error_msg = match.group(1).strip() if match else "无法生成查询"
                return {
                    "sql": raw_sql,
                    "data": [],
                    "chart_suggestion": "text_only",
                    "thought_process": thought_process,
                    "error": error_msg,
                    "token_usage": token_usage.copy(),
                    "is_pseudo_sql": False,
                    "pseudo_message": None,
                    "timings": timings,
                }

            is_chat = "CHAT:" in raw_sql
            prefix = "CHAT:" if is_chat else "CLARIFY:"
            match = re.search(fr"{prefix}\s*(.*?)('|\"|$)", raw_sql)
            pseudo_msg = match.group(1).strip() if match else ""
            return {
                "sql": None,
                "data": [],
                "chart_suggestion": "text_only",
                "thought_process": thought_process,
                "error": f"触发 AI 拦截与反问: {pseudo_msg}",
                "token_usage": token_usage.copy(),
                "is_pseudo_sql": True,
                "pseudo_message": pseudo_msg,
                "timings": timings,
            }

        # ---- 基本格式检查 ----
        clean_sql = strip_sql_fence(raw_sql)
        if clean_sql:
            _p("generating_sql", f"已生成候选 SQL，长度 {len(clean_sql)} 字符，正在做格式检查…")
            if can_stream_sql_draft:
                _p("sql_draft", "已生成候选 SQL，正在进行安全与方言校验…", {
                    "round": round_no,
                    "sql": clean_sql[:4000],
                })
        sql_for_check = re.sub(r'--.*?\n|/\*.*?\*/', '', clean_sql, flags=re.DOTALL).strip()
        if not re.match(r'^(SELECT|WITH)\b', sql_for_check, re.IGNORECASE) or "无法生成" in clean_sql or "抱歉" in clean_sql:
            last_failure_reason = f"第 {round_no} 轮生成的 SQL 不可执行: {clean_sql[:200]}"
            _p("generating_sql", last_failure_reason)
            continue

        # ---- 安全处理与技术校验 ----
        safe_sql, preparation_error = prepare_candidate_sql(clean_sql, round_no, "候选")
        if not safe_sql:
            last_failure_reason = preparation_error
            _p("generating_sql", last_failure_reason)
            continue

        try:
            _p("generating_sql", "SQL 已追加安全行数限制，正在做最终执行前校验…")
            validation_start = time.time()
            pipeline_log(
                "sql_pipeline_validation_started",
                round=round_no,
                sql_chars=len(safe_sql or ""),
            )
            valid, validation_reason = validate_final_sql_before_execution(
                tenant_vn=tenant_vn,
                sql=safe_sql,
                dialect=dialect,
                timeout_sec=timeout_sec,
            )
            raise_if_cancelled()
            record_timing(
                "pipeline.validate_final_sql",
                validation_start,
                round=round_no,
                valid=bool(valid),
                dialect=dialect,
            )
            pipeline_log(
                "sql_pipeline_validation_finished",
                round=round_no,
                elapsed_ms=_elapsed_ms(validation_start),
                valid=bool(valid),
                failure_reason=(str(validation_reason)[:500] if not valid else None),
            )
            if not valid:
                if can_stream_sql_draft:
                    _p("sql_validation", "候选 SQL 未通过数据库校验，正在根据错误定向修复…", {
                        "round": round_no,
                        "passed": False,
                        "reason": validation_reason[:500],
                    })
                repair_succeeded = False
                repair_start = time.time()
                repair_timeout = remaining_llm_timeout()
                pipeline_log(
                    "sql_pipeline_llm_repair_started",
                    round=round_no,
                    request_timeout_sec=(
                        round(repair_timeout, 3) if repair_timeout is not None else None
                    ),
                )
                repair_result = repair_sql_with_validation_error(
                    client=llm_client,
                    model=llm_model,
                    sql=safe_sql,
                    dialect=dialect,
                    validation_error=validation_reason,
                    original_question=question,
                    ddl=(ddl or "") + precise_ddl_supplement,
                    matched_rules=matched_rules,
                    token_usage_tracker=token_usage,
                    timeout_sec=repair_timeout,
                )
                raise_if_cancelled()
                record_timing(
                    "pipeline.llm_repair_sql",
                    repair_start,
                    round=round_no,
                    repaired=bool(repair_result.get("repaired")),
                )
                pipeline_log(
                    "sql_pipeline_llm_repair_finished",
                    round=round_no,
                    elapsed_ms=_elapsed_ms(repair_start),
                    repaired=bool(repair_result.get("repaired")),
                    reason=str(repair_result.get("reason") or "")[:500],
                )
                repaired_sql = repair_result.get("sql") or safe_sql
                if repair_result.get("repaired") and repaired_sql.strip() != safe_sql.strip():
                    repaired_sql, preparation_error = prepare_candidate_sql(repaired_sql, round_no, "LLM 修复后")
                    if not repaired_sql:
                        last_failure_reason = preparation_error
                        _p("generating_sql", last_failure_reason)
                        continue

                    repaired_validation_start = time.time()
                    repaired_valid, repaired_reason = validate_final_sql_before_execution(
                        tenant_vn=tenant_vn,
                        sql=repaired_sql,
                        dialect=dialect,
                        timeout_sec=timeout_sec,
                    )
                    record_timing(
                        "pipeline.validate_repaired_sql",
                        repaired_validation_start,
                        round=round_no,
                        valid=bool(repaired_valid),
                        dialect=dialect,
                    )
                    if repaired_valid:
                        safe_sql = repaired_sql
                        repair_succeeded = True
                    else:
                        last_failure_reason = (
                            f"第 {round_no} 轮最终 SQL 校验失败: {validation_reason}；"
                            f"LLM 修复后仍失败: {repaired_reason}"
                        )
                        _p("generating_sql", last_failure_reason)
                        supplement = _build_precise_ddl_supplement(
                            tenant_vn=tenant_vn,
                            sql=repaired_sql,
                            error_text=f"{validation_reason}\n{repaired_reason}",
                            current_ddl=(ddl or "") + precise_ddl_supplement,
                        )
                        if supplement and supplement not in precise_ddl_supplement:
                            merge_precise_ddl_supplement(supplement)
                            _p("generating_sql", "已根据缺表/缺字段错误补充少量相关 DDL，将进入下一轮精准修复。")
                        clean_sql = repaired_sql
                        continue

                if not repair_succeeded:
                    last_failure_reason = (
                        f"第 {round_no} 轮最终 SQL 校验失败: {validation_reason}；"
                        f"LLM 修复未产生有效 SQL: {repair_result.get('reason', '')}"
                    )
                    _p("generating_sql", last_failure_reason)
                    supplement = _build_precise_ddl_supplement(
                        tenant_vn=tenant_vn,
                        sql=safe_sql,
                        error_text=validation_reason,
                        current_ddl=(ddl or "") + precise_ddl_supplement,
                    )
                    if supplement and supplement not in precise_ddl_supplement:
                        merge_precise_ddl_supplement(supplement)
                        _p("generating_sql", "已根据缺表/缺字段错误补充少量相关 DDL，将进入下一轮精准修复。")
                    continue

            # 技术校验已通过，立即推送可用 SQL，不等待可选 LLM 复核。
            if can_stream_sql_draft:
                _p("sql_validation", "候选 SQL 已通过安全与数据库方言校验。", {
                    "round": round_no,
                    "passed": True,
                    "sql": safe_sql[:4000],
                })

            # A second LLM review is optional.  It is not a security control:
            # AST isolation, read-only checks and real-database validation have
            # already completed above and remain mandatory in fast mode.
            if enable_llm_review:
                _p("generating_sql", "最终 SQL 已通过技术校验，正在进行补充 LLM 审查…")
                review_start = time.time()
                review_timeout = remaining_llm_timeout()
                pipeline_log(
                    "sql_pipeline_llm_review_started",
                    round=round_no,
                    request_timeout_sec=(
                        round(review_timeout, 3) if review_timeout is not None else None
                    ),
                )
                syntax_review = review_sql_syntax_with_llm(
                    client=llm_client, model=llm_model, sql=safe_sql, dialect=dialect,
                    ddl=ddl, question=question, matched_rules=matched_rules,
                    token_usage_tracker=token_usage,
                    timeout_sec=review_timeout,
                )
                raise_if_cancelled()
                record_timing("pipeline.llm_review_sql", review_start, round=round_no,
                              passed=bool(syntax_review.get("passed")), sql_chars=len(safe_sql or ""),
                              reason=str(syntax_review.get("reason") or "")[:300], checks=syntax_review.get("checks") or {})
                pipeline_log(
                    "sql_pipeline_llm_review_finished",
                    round=round_no,
                    elapsed_ms=_elapsed_ms(review_start),
                    passed=bool(syntax_review.get("passed")),
                    reason=str(syntax_review.get("reason") or "")[:500],
                )
                if not syntax_review.get("passed"):
                    last_failure_reason = f"第 {round_no} 轮 LLM 审查未通过: {syntax_review.get('reason', '未知原因')}"
                    _p("generating_sql", last_failure_reason)
                    continue
                reviewed_sql = syntax_review.get("sql") or safe_sql
                if reviewed_sql.strip() != safe_sql.strip():
                    reviewed_sql, preparation_error = prepare_candidate_sql(reviewed_sql, round_no, "LLM 审查改写后")
                    if not reviewed_sql:
                        last_failure_reason = preparation_error
                        _p("generating_sql", last_failure_reason)
                        continue
                    reviewed_validation_start = time.time()
                    reviewed_valid, reviewed_reason = validate_final_sql_before_execution(tenant_vn=tenant_vn, sql=reviewed_sql, dialect=dialect, timeout_sec=timeout_sec)
                    record_timing("pipeline.validate_reviewed_sql", reviewed_validation_start, round=round_no, valid=bool(reviewed_valid), dialect=dialect)
                    if not reviewed_valid:
                        last_failure_reason = f"第 {round_no} 轮 LLM 审查改写后技术校验失败: {reviewed_reason}"
                        _p("generating_sql", last_failure_reason)
                        continue
                    safe_sql = reviewed_sql
            else:
                _p("generating_sql", "SQL 已通过安全与真实方言校验，跳过非必要的模型复审，正在执行查询…")

            if can_stream_sql_draft and enable_llm_review:
                _p("sql_validation", "候选 SQL 已通过安全与数据库方言校验，准备执行。", {
                    "round": round_no,
                    "passed": True,
                    "sql": safe_sql[:4000],
                })

            _p("generating_sql", "最终 SQL 已就绪，正在执行查询…")
            execute_start = time.time()
            pipeline_log(
                "sql_pipeline_execute_started",
                round=round_no,
                sql_chars=len(safe_sql or ""),
                sql_timeout_sec=float(timeout_sec),
            )
            df = execute_sql_with_timeout(
                tenant_vn,
                safe_sql,
                timeout_sec,
                SQL_EXECUTOR,
                cancellation_scope=cancellation_scope,
                cancellation_probe=cancellation_probe,
            )
            record_timing(
                "pipeline.execute_sql",
                execute_start,
                round=round_no,
                row_count=len(df) if df is not None else 0,
            )
            pipeline_log(
                "sql_pipeline_execute_finished",
                round=round_no,
                elapsed_ms=_elapsed_ms(execute_start),
                row_count=len(df) if df is not None else 0,
            )
            _p("generating_sql", f"SQL 执行完成，返回 {len(df) if df is not None else 0} 行，查询耗时 {_elapsed_ms(execute_start)}ms。")
            break  # 执行成功，退出重试循环
        except ExecutionCancelledError:
            pipeline_log(
                "sql_pipeline_cancelled",
                level="warning",
                round=round_no,
                last_failure_reason=str(last_failure_reason or "")[:500],
            )
            raise
        except concurrent.futures.TimeoutError:
            if 'execute_start' in locals():
                record_timing("pipeline.execute_sql_timeout", execute_start, round=round_no)
            last_failure_reason = f"第 {round_no} 轮执行超时（{timeout_sec}s）"
            pipeline_log(
                "sql_pipeline_execute_timeout",
                level="warning",
                round=round_no,
                elapsed_ms=_elapsed_ms(execute_start) if 'execute_start' in locals() else None,
                sql_timeout_sec=float(timeout_sec),
            )
            _p("generating_sql", last_failure_reason)
            continue
        except Exception as exec_err:
            err_msg = str(exec_err)
            hints = []
            # ClickHouse 错误增强：附加常见修复提示，帮助 LLM 在重试时自我纠正
            if (dialect or "").lower() == "clickhouse":
                if "Unknown function" in err_msg or "unknown function" in err_msg.lower():
                    hints.append("可能使用了 MySQL 特有函数，请对照 ClickHouse 函数名映射替换")
                if "Unknown table expression identifier" in err_msg or "Missing columns" in err_msg:
                    hints.append("列名或别名可能不存在于表中，请检查 DDL 确认列名拼写与大小写")
                if "distributed_product_mode" in err_msg:
                    hints.append("多表 JOIN 需追加 SETTINGS distributed_product_mode = 'allow'")
                if "Cannot resolve" in err_msg:
                    hints.append("子查询或 JOIN 引用可能不被 ClickHouse 支持，尝试重写为简单 JOIN")
                if "doesn't exist" in err_msg or "does not exist" in err_msg.lower():
                    hints.append("表名或字段名大小写可能与实际不符，请使用 DDL 中的精确名称")
            if hints:
                hint_text = "；".join(hints)
                err_msg = f"{err_msg} [ClickHouse诊断: {hint_text}]"
            last_failure_reason = f"第 {round_no} 轮执行失败: {err_msg}"
            _p("generating_sql", last_failure_reason)
            supplement = _build_precise_ddl_supplement(
                tenant_vn=tenant_vn,
                sql=safe_sql or clean_sql,
                error_text=err_msg,
                current_ddl=(ddl or "") + precise_ddl_supplement,
            )
            if supplement and supplement not in precise_ddl_supplement:
                merge_precise_ddl_supplement(supplement)
                _p("generating_sql", "已根据缺表/缺字段错误补充少量相关 DDL，将进入下一轮精准修复。")
            continue

    # ---- 结果处理 ----
    if df is None:
        pipeline_log(
            "sql_pipeline_failed",
            level="warning",
            error=str(last_failure_reason or f"所有 {max_rounds} 轮均失败")[:500],
            timing_stages=[item.get("stage") for item in timings],
        )
        return {
            "sql": safe_sql or clean_sql,
            "data": [],
            "chart_suggestion": "text_only",
            "thought_process": thought_process,
            "error": last_failure_reason or f"所有 {max_rounds} 轮均失败",
            "token_usage": token_usage.copy(),
            "is_pseudo_sql": False,
            "pseudo_message": None,
            "timings": timings,
        }

    # NaN/NaT 清洗：转换为 JSON 兼容的 None
    json_data = dataframe_to_json_records(df)
    pipeline_log(
        "sql_pipeline_succeeded",
        row_count=len(json_data),
        timing_stages=[item.get("stage") for item in timings],
    )

    # 启发式图表建议：如果第一条数据包含数值，建议用柱状图
    chart = "table"
    if json_data:
        for k, v in json_data[0].items():
            if isinstance(v, (int, float)):
                chart = "bar"
                break

    return {
        "sql": safe_sql,
        "data": json_data,
        "chart_suggestion": chart,
        "thought_process": thought_process,
        "error": None,
        "token_usage": token_usage.copy(),
        "is_pseudo_sql": False,
        "pseudo_message": None,
        "timings": timings,
    }


# =====================================================================
# 主 API 端点：/api/ask — 自然语言查询入口
# =====================================================================

@router.post("/api/ask")
async def ask_database(request: AskRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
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
        loop.call_soon_threadsafe(queue.put_nowait, {"type": "progress", "stage": stage, "msg": msg, "detail": detail or {}})
        loop.call_soon_threadsafe(queue.put_nowait, {"type": "task", "stage": stage, "status": "running", "msg": msg, "detail": detail or {}})

    async def emit_progress(stage, msg):
        """
        供事件循环内调用的异步进度推送。

        立即将进度事件推入队列并让出控制权，
        确保 SSE 消费者能立即收到数据。
        """
        renew_execution_lease()
        queue.put_nowait({"type": "progress", "stage": stage, "msg": msg})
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
        if isinstance(data.get("data"), list):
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
            if isinstance(sub_result, dict) and isinstance(sub_result.get("data"), list):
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
        tenant_settings = get_effective_tenant_settings(tenant.settings if tenant else None)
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

        # ---- 恢复/校验活跃数据源 ----
        # app_state 是进程内状态，服务重启后租户的 active_db_* 会丢失。
        # 在进入 RAG 前优先从持久化的默认数据源恢复，避免在空数据源上误判为“未训练表结构”。
        if not app_state.active_db_names.get(tenant_id):
            source, source_reason = _resolve_saved_data_source(tenant_settings)
            if source:
                query_trace.add("data_source_restore_started", {
                    "reason": source_reason,
                    "source": _mask_source_for_trace(source),
                })
                await emit_task("data_source_restore_started", "running", "正在恢复租户默认数据源连接…")
                try:
                    restore_start = time.time()
                    from routers.database import _connect_with_source_config
                    await asyncio.to_thread(_connect_with_source_config, source, tenant_id)
                    query_trace.add("data_source_restored", {
                        "source_id": source.get("id", ""),
                        "active_db_name": app_state.active_db_names.get(tenant_id, ""),
                        "active_db_type": app_state.active_db_types.get(tenant_id, ""),
                        "elapsed_ms": _elapsed_ms(restore_start),
                    })
                    await emit_task(
                        "data_source_restored",
                        "done",
                        f"数据源已连接：{app_state.active_db_names.get(tenant_id, '') or source.get('name', '')}",
                    )
                except Exception as e:
                    err_msg = _get_source_error_message(e)
                    query_trace.add("data_source_restore_failed", {
                        "source": _mask_source_for_trace(source),
                        "error": err_msg,
                    })
                    await emit_task("data_source_restore_failed", "error", f"数据源恢复失败：{err_msg}")
                    log_sql_failure_sample(
                        tenant_id=tenant_id,
                        username=username,
                        query=request.query,
                        dialect=source.get("db_type", ""),
                        error=f"数据源恢复失败: {err_msg}",
                        sql=None,
                        query_trace=query_trace.events,
                    )
                    await emit_done(add_total_elapsed({
                        "title": "数据源未连接",
                        "message": f"当前租户保存的数据源无法自动恢复连接：{err_msg}。请先到数据源管理重新连接或切换数据源。",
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
        tenant_vn.client = new_client
        tenant_vn.model = target_llm["model"]
        tenant_vn.config['model'] = target_llm["model"]
        tenant_vn.config['temperature'] = float(tenant_settings.get("temperature", 0.1))
        tenant_vn.temperature = float(tenant_settings.get("temperature", 0.1))

        active_db_name = app_state.active_db_names.get(tenant_id, "")
        active_db_type = app_state.active_db_types.get(tenant_id) or tenant_vn.config.get("dialect", "sqlite")
        tenant_vn.dialect = active_db_type
        tenant_vn.config['dialect'] = active_db_type

        # 注入数据隔离条件：CustomerId 始终与 Tenant ID 对齐
        normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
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

        feedback_instruction = build_feedback_instruction(username)

        # ====== 语义上下文消解 ======
        # 有历史时统一交给规划模型消解指代、继承和歧义，不再以关键词
        # 决定是否为追问。首轮问题无需额外模型调用。
        actual_search_query = request.query
        context_str = ""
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
            context_resolution_public = {
                key: context_resolution.get(key)
                for key in ("action", "standalone_question", "inherited", "overridden", "clarification", "fallback", "error")
            }
            actual_search_query = context_resolution.get("standalone_question") or request.query
            query_trace.add("context_resolution", {
                "action": context_resolution.get("action"),
                "inherited": context_resolution.get("inherited") or [],
                "overridden": context_resolution.get("overridden") or [],
                "fallback": bool(context_resolution.get("fallback")),
                "error": str(context_resolution.get("error") or "")[:200],
                "history_count": len(request.history or []),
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
                    f"{f'，并覆盖 {len(_cg_overridden)} 项旧值' if _cg_overridden else ''}，按追问处理。"
                )
            ),
            {
                "action": _cg_action,
                "inherited": _cg_inherited,
                "overridden": _cg_overridden,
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
        keyword_docs_cache = _load_keyword_docs_from_training_data(tenant_vn, username, tenant_id)
        query_trace.add("keyword_docs_loaded", {
            "doc_count": len(keyword_docs_cache or []),
            "elapsed_ms": _elapsed_ms(keyword_docs_start),
        })

        try:
            # 召回并过滤业务规则（直接调用过滤逻辑，不 monkey-patch 单例）
            rules_start = time.time()
            _raw_docs = tenant_vn.get_related_documentation(question=actual_search_query) or []
            _valid_vector_docs = _filter_rule_docs_by_scope(_raw_docs, username, tenant_id)
            matched_rule_docs = hybrid_retrieve_rule_docs(
                query=actual_search_query,
                vector_docs=_valid_vector_docs,
                keyword_corpus_docs=keyword_docs_cache,
                max_items=8,
            ) or []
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
                dialect_rule = """
            - 【ClickHouse 语法红线】：你当前连接的是 ClickHouse 分析型数据库，必须严格遵守以下语法。ClickHouse 与 MySQL 有本质差异，绝不可照搬 MySQL 写法。
            - 【函数名映射（常见错误，必须对照替换）】：
              a. `IFNULL(a, b)` 必须写成 `ifNull(a, b)`
              b. `DATE_SUB(date, INTERVAL n DAY)` 必须写成 `subtractDays(date, n)`；按月用 `subtractMonths(date, n)`
              c. `DATEDIFF(date1, date2)` 必须写成 `dateDiff('day', date2, date1)`，注意参数顺序与 MySQL 相反
              d. `GROUP_CONCAT(col SEPARATOR ',')` 必须写成 `arrayStringConcat(groupArray(col), ',')`
              e. `REPLACE(str, old, new)`（字符串替换）必须写成 `replaceAll(str, old, new)` 或 `replaceRegexpAll(str, pattern, replacement)`
              f. `NOW()` 返回 DateTime，如需日期比较请用 `today()` 或 `toDate(now())`；`CURDATE()` 必须写成 `today()`
              g. `CONCAT(a, b)` 要求参数均为 String 类型，非字符串列需用 `toString()` 包裹，如 `CONCAT(toString(id), name)`
              h. `CAST(x AS SIGNED)` 必须写成 `toInt64(x)`；`CAST(x AS CHAR)` 必须写成 `toString(x)`；`CAST(x AS DECIMAL)` 必须写成 `toDecimal64(x, scale)`
              i. `YEAR(date_col)` 必须写成 `toYear(date_col)`；`MONTH(date_col)` 必须写成 `toMonth(date_col)`
            - 【多表 JOIN 强制规则】：如果查询涉及两张及以上表，必须在 SQL 末尾追加 `SETTINGS distributed_product_mode = 'allow'`，否则分布式 JOIN 会直接报错。
            - 【列别名不可用于 WHERE】：SELECT 中定义的别名不能在 WHERE 子句中引用，只能在 ORDER BY 和 HAVING 中使用。WHERE 中必须使用原始表达式或子查询。
            - 【中文别名必须引用】：如果最终输出中文或包含特殊字符的列别名，必须使用反引号包裹，例如 AS `本月注册会员总数`。内部子查询可使用英文别名辅助计算，但最外层 SELECT 必须转为中文展示别名。
            - 【GROUP BY 严格模式】：SELECT 中的所有非聚合字段必须出现在 GROUP BY 中。
            - 【大小写敏感】：ClickHouse 默认大小写敏感。表名、列名必须与数据库中的实际名称完全一致。如不确定，优先使用原始 DDL 中出现的拼写。
            - 【字符串比较】：ClickHouse 默认大小写敏感，`WHERE name = 'abc'` 不会匹配 'ABC'。如需忽略大小写，使用 `lower(name) = lower('abc')`。
            - 【UNION ALL 替代 UNION】：使用 `UNION ALL` 代替 `UNION`。
            - 【窗口函数】：支持 `ROW_NUMBER()`、`RANK()` 等窗口函数，可自由使用。
            - 【子查询关联限制】：ClickHouse 对关联子查询支持有限，优先使用 JOIN 代替 WHERE 中的子查询关联。
                """

            # ---- 最终展示列别名规则（按数据库方言区分）----
            output_alias_quote = '"' if active_db_type in {"postgresql", "sqlite"} else "`"
            final_output_alias_rule = f"""
            - 【最终展示列中文别名铁律】：最终返回给前端展示的最外层 SELECT 字段必须使用清晰的中文别名，禁止把 `Id`、`Name`、`CreatedAt`、`Mobile`、`CustomerId`、`registered_member_count` 等物理字段名或英文下划线别名直接暴露给用户。
              · 明细/名单类查询示例：`m.Id AS {output_alias_quote}会员ID{output_alias_quote}, m.Name AS {output_alias_quote}会员姓名{output_alias_quote}, m.CreatedAt AS {output_alias_quote}注册时间{output_alias_quote}`
              · 统计/指标类查询示例：`COUNT(*) AS {output_alias_quote}本年注册会员数{output_alias_quote}`
              · 如果使用子查询或派生表，内层可使用稳定的英文别名方便计算，但最外层 SELECT 必须再次转成中文别名。
              · 中文别名或包含特殊字符的别名必须使用当前数据库支持的引用符包裹，本数据库示例引用符为 {output_alias_quote}中文列名{output_alias_quote}。
              · WHERE / JOIN / GROUP BY / HAVING 中不要引用中文展示别名，应使用原始字段、表达式或内层英文别名。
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

            # ---- 系统级 Prompt 组件 ----
            # 业务逻辑防坑指南
            domain_prompt = """
            【专属业务逻辑防坑指南（极其重要）】
            1. 活动参与有效性：只要查询涉及到 `afe_activity_record`，必须强制追加条件：`(IsRebate = 0 OR IsRebate IS NULL)` 过滤返利。
            2. ParticipantId 陷阱：只有当 `afe_activity` 表的 `SuitableTarget = 'Customer'` 时，`ParticipantId` 才是会员ID (`mka_memberses.Id`)。如果是其他角色，绝不可关联会员表！
            3. 首购判定红线：判断首购【绝对禁止】使用扫码表或活动表（系统没有 IsFirstBuy 字段）。首购时间必须且只能通过 `fls_firstbuy_member` 表的 `MIN(CreatedAt)` 聚合得出！
            4. 积分与余额口径：计算会员可用积分余额必须使用主表 `TotalPoints - UsePoints`。统计积分增减【次数】时，去 `mka_integraldetails` 表按 `PointType` (0=收入, 1=支出) 统计，绝不能用积分流水去累加算余额！
            5. 【复杂嵌套与别名红线】：当你需要使用 UNION ALL 将多张表合并为一个派生表（Subquery）时，在最外层的 SELECT 或 WHERE 中，【绝对禁止】再使用底层物理表的别名（如 i.UserId 或 a.ParticipantId），你必须直接使用派生表向外暴露的字段名！
            """

            # 数据物理隔离红线
            isolation_prompt = f"""
            【数据物理隔离红线（最高优先级）】
            当前提问的用户属于企业租户标识：'{normalized_customer_id}'。
            为了防止数据越权泄露，你生成的 SQL 中，只要查询的主体业务表中包含企业区分字段（通常为 CustomerId），你【必须强制】加入过滤条件：
            `CustomerId = '{normalized_customer_id}'`

            致命错误规避指南（子查询与 OR 逻辑）：
            1. 子查询防丢列：如果执行多表 JOIN 或子查询，请务必将租户隔离条件（`CustomerId = '{normalized_customer_id}'`）直接写在该实体表【最内层的子查询 WHERE 条件中】，而不是最外层！否则会引发 Unknown column 报错。
            2. 逻辑优先级陷阱：如果你的 WHERE 语句中包含 `OR` 逻辑，【必须】使用括号 `( )` 将业务条件严格包裹，防止 `OR` 击穿 `AND CustomerId = ...` 的安全隔离防线！
            """

            # 智能意图路由与反脑补指令
            current_time_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            clarify_instruction = f"""
            {isolation_prompt}
            {domain_prompt}

            【当前时间基准（极度重要）】
            当前系统时间是：{current_time_str}（仅供你判断"本月"、"今年"等词对应哪段时间，禁止将此时间戳硬编码进 SQL）。

            时间写法规则（必须严格遵守）：
            - 【相对时间词 → 必须用 SQL 动态函数】：当用户使用"今天"、"本月"、"今年"、"昨天"、"近N天"、"最近N个月"、"近一年"等相对时间词时，
              必须使用当前数据库（{active_db_type}）的原生动态时间函数，范例如下：{time_func_examples}
            - 【用户明确指定日期 → 可以使用固定值】：当用户在问题中说了具体日期（如"查询2024年1月的数据"、"统计3月15日到4月20日"），直接使用该具体日期即可。
            绝不能用你训练知识中的旧时间（如2024年）代替用户未指定的时间范围！

            【智能意图路由与反脑补指令 - 极度重要】
            1. SQL生成绝对优先：如果用户的提问包含"查询"、"统计"、"计算"、"分布情况"、"排名"、"对比"等，不管问题多长、多复杂，这都是一个标准的数据库查询请求，你【必须】正常生成可执行的 SQL！
            2. 拒绝无数据的小作文：【仅当】用户明确使用诸如"根据上方数据写报告"、"总结一下刚才的结果"、"深度分析上面表格文字"等词汇时，你才允许输出伪 SQL 进行引导：
               SELECT 'CHAT: 为了保证分析的深度与准确性，请您点击该数据卡片右上角的【AI 深度分析】按钮，系统会将数据全量喂给专门的分析引擎为您出具报告。'
            3. 词义字面映射：提问中如果存在可以通过数据库表结构(Schema)推导的词，请直接生成正常 SQL，不要反问！
            4. 抽象指标拦截（最高优先级）：当提问中包含【极度抽象的业务评价指标（如：流失、活跃、沉睡、高价值、翘客等）】，且你在下方的业务规则字典中找不到它的计算公式，或者缺乏具体的定义（例如：到底多少天没购买才算"流失"？）时，你【必须强制】输出伪 SQL 反问其业务定义。
               格式示例：SELECT 'CLARIFY: 请问您对【该指标】的准确业务定义是什么？（例如：超过90天未购买、积分大于5000等）'
            5. 规则优先级：带有 [TENANT:{tenant_id}] 的企业规则优先级高于 [GLOBAL] 全局规则！
            6. 触发警报：当且仅当满足第 4 条时，强制输出伪 SQL：
               SELECT 'CLARIFY: 请问您对【该抽象指标】的准确定义是什么？'
            7. 【时间参数缺失反问】：如果用户查询的是高复杂度的业务指标（如复购、首购），且参考规则明确要求时间过滤，但在用户的提问中【完全没有包含】任何时间限制时，允许反问时间。
               如果用户的提问中【已经包含】了明确的时间词汇（如：近一个月、今年、所有历史等），需要按照当前时间推断，你【禁止】触发此条时间反问！如果此时你依然觉得缺少信息，请回头检查是否应该触发第 4 条（抽象指标拦截）去询问业务定义！

            【输出约束（用于快速、安全执行）】
            先在内部完成业务口径、字段、关联和时间范围判断；不要输出思考过程、解释或 Markdown。
            除非需要按上述规则发起 CLARIFY/CHAT，否则只输出一条可执行的 SELECT/WITH SQL。
            用户可见的取数计划由系统根据已确认来源、校验结果和执行轨迹生成，不能把未校验草稿当成结论。

            【SQL 语法与图表渲染极度严格限制（防崩溃）】
            无论用户问什么，当你生成真实 SQL 时必须遵守：
            {dialect_rule}
            {final_output_alias_rule}
            - 【用户指标完整性】：用户明确要求的指标必须全部返回。如果用户同时询问次数、数量、人数、金额等多个指标，可以在同一条 SQL 中返回多个数值列；前端不适合画图时使用表格展示，不得为了图表渲染删除用户要求的指标。
            - 【聚合嵌套红线】：当你需要统计"满足某类聚合特征的对象总数"时，【绝对禁止】在同一层 SELECT 中同时使用 COUNT(DISTINCT 对象) 和 HAVING 聚合特征！你【必须】使用嵌套结构：内层子查询负责 GROUP BY 和 HAVING 筛选，最外层主查询负责 COUNT 总计。
            - 【全局衍生指标换算铁律】：如果查询"占比"、"比例"、"某某率"，你【必须】自己在 SQL 中进行除法运算！
               a. 必须合并为单列输出，使用格式 `ROUND(分子 / 分母, 4) AS 指标名`。
               b. 【绝对禁止】在 SQL 中乘以 100！必须保留 4 位小数（例如 0.0002 代表 0.02%），若你在 SQL 中乘 100 会导致图表数据放大一百倍的严重错误！
            """

            # 获取相关表 DDL
            # 语义鸿沟问题：业务词（如"活跃会员"）不出现在 DDL 文本里，向量检索无法
            # 直接命中正确的表。解决方案：先从知识库里找最相似的 SQL 示例，这些示例
            # 已经编码了"业务问题 → 正确表"的映射。用示例里的表名作为 DDL 检索的补充
            # 线索，打破 filter_similar_sql_items 的循环依赖。
            _early_sql_items: list = []
            if not getattr(request, 'force_refresh', False):
                _early_sql_items = get_cached_rag_similar(question_cache_key) or []
                if not _early_sql_items:
                    try:
                        _early_sql_items = tenant_vn.get_similar_question_sql(actual_search_query) or []
                        set_cached_rag_similar(question_cache_key, _early_sql_items)
                    except Exception:
                        _early_sql_items = []

            # 两个独立来源并行补充，互为保障：
            # 来源A：命中的业务规则文档里显式标注的表名（人工编写、语义明确，
            #        此时 matched_rule_docs 已检索完毕，直接可用）。包含强规则候选表，
            #        避免规则要求使用某表但 DDL 向量召回因注释稀疏漏掉该表。
            _rule_supplemental_tables = extract_rule_referenced_tables(prompt_rule_docs, max_docs=3)
            _rule_supplemental_tables.update(forced_table_candidates or set())
            # 来源B：已匹配的 SQL 示例里引用的表名（直接编码"问题→表"映射，
            #        弥补规则文档未明确提及、但历史 SQL 用过的表）
            _relevant_early_sql_items = filter_sql_items_by_relevance(
                actual_search_query,
                _early_sql_items,
                max_items=3,
            )
            _sql_supplemental_tables = collect_tables_from_sql_examples(
                _relevant_early_sql_items,
                active_db_type,
            )
            _supplemental_tables = _rule_supplemental_tables | _sql_supplemental_tables
            _supplemental_evidence_quality = max(
                retrieved_context.retrieval_quality.get("rules", 0.0)
                if _rule_supplemental_tables else 0.0,
                estimate_similar_sql_quality(actual_search_query, _relevant_early_sql_items)
                if _sql_supplemental_tables else 0.0,
            )

            ddl_start = time.time()
            vector_related_ddl = tenant_vn.get_related_ddl(actual_search_query)
            ddl_corpus = _load_ddl_docs_from_training_data(tenant_vn)
            related_ddl = hybrid_retrieve_ddl(
                query=actual_search_query,
                vector_ddl=vector_related_ddl or "",
                ddl_corpus=ddl_corpus,
                max_items=rag_ddl_top_k,
                supplemental_table_names=_supplemental_tables or None,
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
                "vector_ddl_chars": len(vector_related_ddl or ""),
                "ddl_corpus_count": len(ddl_corpus),
                "configured_top_k": rag_ddl_top_k,
                "quality": retrieved_context.retrieval_quality.get("ddl", 0.0),
                "tables_with_customer_id": sorted(extract_tables_with_column_from_ddl(related_ddl or "")),
                "table_count": len(extract_table_names_from_ddl(related_ddl or "")),
                "elapsed_ms": _elapsed_ms(ddl_start),
            })
            _retrieved_tables = sorted(extract_table_names_from_ddl(related_ddl or ""))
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
            # 来源精选与 SQL 生成并行：不再串行阻塞主线程。
            # 结果写入 source_selection_state，供后续三重交集确认读取；
            # emit_done 会先等待 source_selection_task，保证 sources_discovered 先于 done 入队。
            source_selection_state: dict = {
                "candidates": None,
                "response": None,
                "previewed_keys": None,
            }

            async def _run_source_selection_in_background():
                # 1) LLM 精选（在独立线程执行，不阻塞事件循环）
                try:
                    sel_candidates, sel_response = await asyncio.to_thread(
                        select_relevant_sources,
                        client=planner_client,
                        model=planner_llm["model"],
                        question=actual_search_query,
                        candidates=all_source_candidates,
                        forced_tables=forced_table_candidates,
                        forbidden_tables=forbidden_table_candidates,
                        max_sources=SOURCE_PREVIEW_MAX_WORKERS,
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

                # 2) 用户已中断则不再发布来源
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
                    "selection_mode": (
                        "llm" if sel_response is not None else "deterministic_fallback"
                    ),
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
                _selected_names = _join_preview(
                    [str(s.get("display_name") or s.get("source_key")) for s in pub_sources]
                )
                await emit_analysis_event("sources_discovered", {
                    "run_id": request.analysis_run_id,
                    "sources": pub_sources,
                    "non_blocking": True,
                    "message": (
                        f"LLM 已从 {len(all_source_candidates)} 个 RAG 候选中精选 {len(pub_sources)} 个交集来源"
                        f"{f'：{_selected_names}' if _selected_names else ''}。"
                        "SQL 生成后，将按「最终展示来源 = RAG 召回 ∩ LLM 精选 ∩ SQL 实际使用」再取一次交集确认。"
                    ),
                })

                mark_run_status(
                    request.analysis_run_id,
                    tenant_id,
                    username,
                    "PLANNING",
                    "相关数据来源已展示，正在自动规划分析步骤…",
                )

            # 立即创建后台任务；主流程继续走 SQL 生成，两者并行。
            source_selection_task = asyncio.create_task(_run_source_selection_in_background())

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
                        max_columns=8,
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
                    preview_rows = mask_source_preview_rows(
                        dataframe_to_json_records(df_preview),
                        can_view_sensitive="view_sensitive_preview" in role_policies,
                    )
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
                            preview_rows = label_source_preview_rows(
                                preview_rows,
                                source_preview_column_labels(
                                    dataframe_to_json_records(describe_df), spec.selected_columns
                                ),
                            )
                        except Exception as describe_error:
                            logger.info(
                                "source_preview_labels_unavailable",
                                source_id=source_id,
                                error_type=type(describe_error).__name__,
                            )
                    artifact = record_artifact(
                        request.analysis_run_id,
                        tenant_id,
                        username,
                        title=f"{public_source.get('display_name', '关联数据')}预览",
                        data=preview_rows,
                        artifact_type="source_preview",
                        query_sql=spec.sql,
                        source_snapshot={"source_id": source_id, "preview": True},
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

            if not related_ddl:
                # 无 DDL 时后台来源精选没有意义（候选为空），取消以免残留事件。
                if source_selection_task is not None:
                    source_selection_task.cancel()
                retrieved_context.confidence = estimate_retrieval_confidence(retrieved_context)
                query_trace.add("rag_quality_gate_blocked", {
                    "reason": "missing_ddl",
                    "retrieval": retrieved_context.to_trace(),
                })
                await emit_task(
                    "rag_quality_gate_blocked",
                    "error",
                    "未召回到可用表结构，已停止生成 SQL，避免猜表或猜字段。",
                    {"reason": "missing_ddl", "retrieval": retrieved_context.to_trace()},
                )
                log_sql_failure_sample(
                    tenant_id=tenant_id,
                    username=username,
                    query=request.query,
                    dialect=active_db_type,
                    error="RAG 质量闸门拦截：未召回到 DDL",
                    sql=None,
                    query_trace=query_trace.events,
                    matched_rules=matched_rule_docs,
                    matched_experiences=similar_items,
                )
                await emit_done(add_total_elapsed({
                    "title": "缺少表结构",
                    "message": "当前问题没有召回到可用表结构，系统已停止生成 SQL，避免猜表或猜字段。请先在知识库中训练相关表，或换一种包含明确业务对象/表含义的问法。",
                    "sql": None,
                    "data": [],
                    "error": "RAG 质量闸门拦截：未召回到 DDL",
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "thought_process": "",
                    "token_usage": {"user": user_bubble_tokens, "ai": 0},
                }))
                return
            ddl_reminder = f"\n【当前任务涉及的表结构参考】\n{related_ddl}\n" if related_ddl else ""

            # 组装最终 prompt
            final_query = (
                f"{ddl_reminder}\n"
                f"{matched_rules_prompt}\n"
                f"{template_guidance}\n"
                f"{clarify_instruction}\n"
                f"{feedback_instruction}\n\n"
                f"{context_str}\n"
                f"基于上述信息，请回答当前最新问题: {actual_search_query}"
            )

            # 保存完整 prompt 供前端展示
            sql_generation_prompt = final_query

            # ====== 复杂问题多智能体管线 ======
            if tenant_settings.get("enable_complex_planner", True):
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
                        engine.run, actual_search_query, context_str, related_ddl or "",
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
                        similar_items = tenant_vn.get_similar_question_sql(actual_search_query) or []
                    except Exception:
                        similar_items = []
                    set_cached_rag_similar(question_cache_key, similar_items)
                raw_similar_count = len(similar_items or [])
                similar_items = filter_similar_sql_items(
                    similar_items=similar_items or [],
                    current_ddl=related_ddl or "",
                    dialect=active_db_type,
                    max_items=3,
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
            pipeline_result = await asyncio.to_thread(
                run_sql_generation_pipeline,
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
                pre_generated_sql=cached_sql,
                forced_table_candidates=forced_table_candidates if ENABLE_RULE_STRICT_TABLE_CHECK else None,
                forbidden_table_candidates=forbidden_table_candidates if ENABLE_RULE_STRICT_TABLE_CHECK else None,
                ddl=related_ddl,
                matched_rules=prompt_rule_docs,
                enable_llm_review=bool(tenant_settings.get("analysis_llm_sql_review_enabled", False)),
                can_stream_sql_draft=can_view_sql_payload,
                on_progress=emit_threadsafe,
                cancellation_scope=request.analysis_run_id,
                cancellation_probe=lambda: is_run_interrupted(
                    request.analysis_run_id, tenant_id, username
                ),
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

            sql_generation_prompt = final_query + similar_sql_hint

            # ---- 处理 CLARIFY / CHAT 伪 SQL ----
            if pipeline_result["is_pseudo_sql"]:
                final_usage = merge_token_usage(request_token_usage, pipeline_result.get("token_usage") or {})
                final_usage["user"] = user_bubble_tokens
                await emit_done(add_total_elapsed({
                    "message": pipeline_result["pseudo_message"],
                    "sql": None,
                    "data": [],
                    "error": pipeline_result["error"],
                    "chart_suggestion": None,
                    "suggestions": [],
                    "thought_process": pipeline_result["thought_process"],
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
            source_candidates = source_selection_state.get("candidates") or []
            previewed_source_keys = source_selection_state.get("previewed_keys") or set()

            # 三重交集确认最终来源：
            #   RAG 召回（候选全量）∩ LLM 精选（只从 RAG 候选中过滤，即交集子集）
            #   → SQL 实际使用的表再次与上述交集取交集。
            # 因此这里基于 LLM 精选结果（而非 RAG 全量候选）做 SQL 交叉验证，
            # 保证最终展示的来源始终落在三重交集内；RAG 召回但未被 LLM 精选、
            # 或 LLM 精选但 SQL 未实际使用的表，都不会被标成“已确认来源”。
            confirmed_candidates = sources_for_sql(source_candidates, safe_sql, active_db_type)
            confirmed_keys = {str(item.get("source_key") or "").lower() for item in confirmed_candidates}
            for preview_task, _, preview_key in pending_source_previews:
                if preview_key not in confirmed_keys and not preview_task.done():
                    preview_task.cancel()
            confirmed_public_sources = reconcile_sources(
                request.analysis_run_id,
                tenant_id,
                username,
                confirmed_candidates,
            )
            await emit_agent_trajectory(
                "核对候选来源是否实际参与取数",
                f"SQL 引用的表与“RAG 召回 ∩ LLM 精选”交集取交集后，确认 {len(confirmed_public_sources)} 个实际取数来源。",
                "最终展示的来源 = RAG 召回 ∩ LLM 精选 ∩ SQL 实际使用；RAG 召回但未精选、或精选但 SQL 未使用的表不视为已确认来源。",
                "先向用户交付可查看的查询结果，再决定是否需要补充核验。",
            )
            await emit_analysis_event("sources_verified", {
                "sources": confirmed_public_sources,
                "message": (
                    f"来源已三重交集确认：RAG 召回 {len(all_source_candidates)} 个 → LLM 精选 {len(source_candidates)} 个 "
                    f"→ SQL 实际取数 {len(confirmed_public_sources)} 个："
                    f"{'、'.join(str(s.get('display_name') or s.get('source_key')) for s in confirmed_public_sources[:5]) or '无'}。"
                ),
            })
            for candidate, public_source in zip(confirmed_candidates, confirmed_public_sources):
                source_key = str(candidate.get("source_key") or "").lower()
                if source_key in previewed_source_keys or not can_preview_sources:
                    continue
                previewed_source_keys.add(source_key)
                task = asyncio.create_task(prepare_source_preview(candidate, public_source))
                pending_source_previews.append((task, str(public_source.get("id") or ""), source_key))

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

                【chart字段极度严苛的红线规则】：
                1. 仅限可选值：table, bar, line, pie
                2. 【一票否决】：如果【系统物理判定】为"否"，【强制】输出 table，绝对禁止画图！
                3. 【一票否决】：如果用户明确是在查"明细"、"名单"或数据只有 1 条，【强制】输出 table！
                4. 【强烈建议画图】：如果【系统物理判定】为"是"，且含有分类维度，请务必选择 bar, line 或 pie！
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
            (
                f"结果整理完成：{_fmt_rows} 行 × {_fmt_cols} 列"
                + (f"，建议展示为 {chart_suggestion or 'table'}" if not formatting_skipped else "")
                + f"，生成 {len(suggestions)} 个追问。"
            ),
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
        while True:
            event = await queue.get()
            yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
            if event["type"] in ("done", "error"):
                break

    return StreamingResponse(_stream(), media_type="text/event-stream")


# =====================================================================
# 直接 SQL 执行端点
# =====================================================================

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
        normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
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
    tenant_settings = get_effective_tenant_settings(tenant.settings if tenant else None)
    if request.automatic and not tenant_settings.get("analysis_auto_report_enabled", True):
        raise HTTPException(status_code=409, detail="自动综合报告尚未对当前租户开启")
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
    if not target_llm:
        raise HTTPException(status_code=400, detail="未配置可用大模型")
    client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])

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
    prompt, input_summary = build_analysis_prompt(request.query, analysis_data, analysis_sub_results)
    return client, target_llm, owned_run, owned_artifacts, prompt, input_summary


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
    client, target_llm, owned_run, owned_artifacts, prompt, input_summary = _prepare_analysis_context(
        request, current_user, db
    )
    resp = await asyncio.to_thread(
        client.chat.completions.create,
        model=target_llm["model"],
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
    )
    analysis = (resp.choices[0].message.content or "").strip()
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
    client, target_llm, owned_run, owned_artifacts, prompt, input_summary = _prepare_analysis_context(
        request, current_user, db
    )
    event_loop = asyncio.get_running_loop()
    delta_queue: asyncio.Queue = asyncio.Queue()

    def produce_deltas():
        try:
            response_stream = client.chat.completions.create(
                model=target_llm["model"],
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                stream=True,
            )
            for chunk in response_stream:
                choices = getattr(chunk, "choices", None) or []
                delta = getattr(choices[0].delta, "content", None) if choices else None
                if delta:
                    event_loop.call_soon_threadsafe(delta_queue.put_nowait, ("delta", delta))
            event_loop.call_soon_threadsafe(delta_queue.put_nowait, ("done", None))
        except Exception:
            event_loop.call_soon_threadsafe(delta_queue.put_nowait, ("error", None))

    async def event_stream():
        yield f"data: {json.dumps({'type': 'report_status', 'data': {'status': 'generating', 'message': 'Agent 正在核对数据并生成报告…'}}, ensure_ascii=False)}\n\n"
        worker = asyncio.create_task(asyncio.to_thread(produce_deltas))
        parts = []
        while True:
            try:
                event_type, payload = await asyncio.wait_for(delta_queue.get(), timeout=10)
            except asyncio.TimeoutError:
                heartbeat = {"type": "report_status", "data": {"status": "generating", "message": "Agent 仍在核对数据，报告生成中…"}}
                yield f"data: {json.dumps(heartbeat, ensure_ascii=False)}\n\n"
                continue
            if event_type == "delta":
                parts.append(payload)
                yield f"data: {json.dumps({'type': 'report_delta', 'data': {'delta': payload}}, ensure_ascii=False)}\n\n"
                continue
            if event_type == "error":
                yield f"data: {json.dumps({'type': 'error', 'message': '报告生成暂未完成，数据结果不受影响。'}, ensure_ascii=False)}\n\n"
                break
            analysis = "".join(parts).strip()
            if not analysis:
                yield f"data: {json.dumps({'type': 'error', 'message': '报告未生成有效内容，数据结果不受影响。'}, ensure_ascii=False)}\n\n"
                break
            report = _persist_analysis_report(
                db, owned_run, owned_artifacts, analysis, input_summary,
                target_llm["model"], request.automatic,
            )
            prompt_tokens = get_token_count(prompt, target_llm["model"])
            completion_tokens = get_token_count(analysis, target_llm["model"])
            done_payload = {
                "type": "done",
                "data": {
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
                },
            }
            yield f"data: {json.dumps(done_payload, ensure_ascii=False, default=str)}\n\n"
            break
        await worker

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
    tenant_settings = get_effective_tenant_settings(tenant.settings if tenant else None)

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
    tenant_settings = get_effective_tenant_settings(tenant.settings if tenant else None)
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
    tenant_settings = get_effective_tenant_settings(tenant.settings if tenant else None)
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
            records.append({
                "tenant_id": tenant_id,
                "username": username,
                "query": request.query,
                "answer": request.answer,
                "sql": request.sql,
                "feedback_type": request.feedback_type,
                "feedback_reason": request.feedback_reason,
                "timestamp": time.time()
            })
            # 保留最近 500 条记录
            if len(records) > 500:
                records = records[-500:]

        save_feedback_records(records)

    update_qa_feedback_log(tenant_id, username, request.query, request.feedback_type)
    if request.feedback_type == "cancel_dislike":
        print(f"[反馈记录] 用户取消点踩，已从 answer_feedback.json 删除 {deleted_count} 条记录。")
        return {"status": "success", "deleted_count": deleted_count}
    return {"status": "success"}
