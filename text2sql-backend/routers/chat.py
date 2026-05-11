import re, json, random, os, asyncio
from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
import concurrent.futures
import time
from threading import Lock
from openai import OpenAI
import tiktoken

from schemas.payloads import AskRequest, RunSQLRequest, AnalyzeRequest, RefreshSuggestionsRequest, ExtractRuleRequest, AnswerFeedbackRequest
from core.state import app_state
from core.config import DATA_DIR, get_default_tenant_settings
from core.security import get_current_user
from core.vanna_custom import normalize_customer_id

# 引入数据库引擎
from core.db import get_db
from core.models import Tenant

import sqlglot
from sqlglot import exp

# =====================================================================
# 审计日志引擎 (Audit Logger)
import sqlite3
import datetime

QA_LOG_DB = os.path.join(DATA_DIR, "qa_audit_log.db")

def get_token_count(text: str, model="gpt-3.5-turbo"):
    """精确计算字符串的 token 数"""
    if not text:
        return 0
    try:
        encoding = tiktoken.encoding_for_model(model)
    except KeyError:
        encoding = tiktoken.get_encoding("cl100k_base")
    return len(encoding.encode(str(text)))

def init_audit_db():
    """初始化日志文件，如果文件不存在会自动创建"""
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
init_audit_db()

def log_qa_record(tenant_id, username, query, answer, sql, tables, elapsed_time, model, enable=True):
    if not enable:
        return
    """增量写入一条新的问答记录"""
    tables_str = ",".join(tables) if tables else ""
    created_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with sqlite3.connect(QA_LOG_DB) as conn:
            conn.execute("""
                INSERT INTO qa_logs 
                (tenant_id, username, query, answer, generated_sql, used_tables, elapsed_time, actual_model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (tenant_id, username, query, answer, sql or "", tables_str, elapsed_time, model, created_at))
    except Exception as e:
        print(f"⚠️ [审计日志] 记录问答失败: {e}")

def update_qa_feedback_log(tenant_id, username, query, feedback_type, enable=True):
    if not enable:
        return
    """当用户点赞/踩时，精准更新该用户最近一次问的这个问题的反馈状态"""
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
            """, (feedback_type, tenant_id, username, query))
            print(f"📝 [审计日志] 已将反馈 [{feedback_type}] 增量更新至日志文件中。")
    except Exception as e:
        print(f"⚠️ [审计日志] 更新反馈失败: {e}")
# =====================================================================





def auto_inject_tenant_isolation(raw_sql: str, tenant_id: str, isolate_col: str = "CustomerId", dialect: str = "mysql") -> str:
    """
    使用 AST 解析器，安全地为 SQL 中的每个查询块注入租户隔离条件
    """
    try:
        # 将字符串解析为 AST 语法树
        expression = sqlglot.parse_one(raw_sql, read=dialect)
        
        # 遍历所有的 SELECT 查询块（包括主查询和所有子查询）
        for select in expression.find_all(exp.Select):
            # 找到当前 SELECT 块中 FROM 的主表别名（如果没有别名，就用表名）
            # 这可以防止 JOIN 时出现 "Column is ambiguous" (列名歧义) 报错
            table_alias = None
            if select.args.get("from"):
                from_exp = select.args["from"].this
                table_alias = from_exp.alias_or_name
            
            # 如果这是一个针对具体表的查询，我们强行注入 WHERE 条件
            if table_alias:
                # 构造条件：别名.CustomerId = 'tenant_id'
                isolation_condition = f"{table_alias}.{isolate_col} = '{tenant_id}'"
                
                # 安全追加到 WHERE 子句中 (sqlglot 会自动处理 AND 逻辑和优先级括号)
                select.where(isolation_condition, copy=False, append=True)
                
        # 将修改后的语法树重新转回 SQL 字符串 (MySQL 方言)
        return expression.sql(dialect=dialect, pretty=True)
        
    except Exception as e:
        print(f"[AST 解析失败] 无法安全注入隔离条件: {e}")
        # 如果解析失败（比如大模型写了严重畸形的 SQL），退回到物理掐断策略
        return None

router = APIRouter()
FEEDBACK_FILE = os.path.join(DATA_DIR, "answer_feedback.json")
feedback_lock = Lock()

SQL_EXECUTOR_MAX_WORKERS = int(os.getenv("SQL_EXECUTOR_MAX_WORKERS", "24"))
SQL_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=SQL_EXECUTOR_MAX_WORKERS)

# 是否启用"规则表名强校验"（默认关闭，避免误杀正常查询）
ENABLE_RULE_STRICT_TABLE_CHECK = os.getenv("ENABLE_RULE_STRICT_TABLE_CHECK", "false").lower() == "true"

SQL_EXACT_CACHE_TTL_SEC = int(os.getenv("SQL_EXACT_CACHE_TTL_SEC", "1800"))
RAG_SIMILAR_CACHE_TTL_SEC = int(os.getenv("RAG_SIMILAR_CACHE_TTL_SEC", "300"))
cache_lock = Lock()
exact_sql_cache = {}
rag_similar_cache = {}


def normalize_question_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def build_question_cache_key(tenant_id: str, db_name: str, llm_id: str, question: str) -> str:
    normalized_q = normalize_question_text(question)
    return f"{tenant_id}::{db_name or ''}::{llm_id or ''}::{normalized_q}"


def _prune_expired_cache(cache_map: dict, ttl_sec: int, now_ts: float):
    expired_keys = [k for k, v in cache_map.items() if now_ts - v.get("ts", 0) > ttl_sec]
    for k in expired_keys:
        cache_map.pop(k, None)


def get_cached_exact_sql(cache_key: str) -> str:
    now_ts = time.time()
    with cache_lock:
        _prune_expired_cache(exact_sql_cache, SQL_EXACT_CACHE_TTL_SEC, now_ts)
        hit = exact_sql_cache.get(cache_key)
        if not hit:
            return ""
        hit["ts"] = now_ts
        return hit.get("sql", "")


def set_cached_exact_sql(cache_key: str, sql: str, source: str = "llm"):
    if not sql:
        return
    now_ts = time.time()
    with cache_lock:
        exact_sql_cache[cache_key] = {"sql": sql, "source": source, "ts": now_ts}


def get_cached_rag_similar(cache_key: str):
    now_ts = time.time()
    with cache_lock:
        _prune_expired_cache(rag_similar_cache, RAG_SIMILAR_CACHE_TTL_SEC, now_ts)
        hit = rag_similar_cache.get(cache_key)
        if not hit:
            return None
        hit["ts"] = now_ts
        return hit.get("items")


def set_cached_rag_similar(cache_key: str, items: list):
    now_ts = time.time()
    with cache_lock:
        rag_similar_cache[cache_key] = {"items": items or [], "ts": now_ts}

def load_feedback_records():
    if not os.path.exists(FEEDBACK_FILE):
        return []
    try:
        with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []

def save_feedback_records(records: list):
    with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

def build_feedback_instruction(username: str) -> str:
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

    # if disliked:
    #     lines.append("用户近期点踩问题（避免重复）：")
    #     for idx, item in enumerate(disliked, start=1):
    #         q = (item.get("query") or "").strip()[:80]
    #         a = (item.get("answer") or "").strip().replace("\n", " ")[:120]
    #         lines.append(f"{idx}. 问题: {q}；不满意点参考: {a}")

    lines.append("请在本次回答中尽量贴合用户点赞风格，并避免重现点踩中的表达或推理方式。")
    return "\n".join(lines)

# SQL 安全与限流拦截器
def enforce_sql_limit(sql: str, max_limit: int = 500, dialect: str = "mysql") -> str:
    clean_sql = sql.strip().strip(";")
    upper_sql = clean_sql.upper()
    
    if not upper_sql.startswith("SELECT") or "LIMIT" in upper_sql:
        return clean_sql

    if re.match(r'^SELECT\s+(COUNT|SUM|AVG|MAX|MIN)\s*\(', upper_sql) and "GROUP BY" not in upper_sql:
        return clean_sql

    print(f"[安全防御] 拦截到无限制查询，已自动追加 LIMIT {max_limit}")
    if (dialect or "").lower() == "clickhouse":
        marker_match = re.search(r"\b(SETTINGS|FORMAT)\b", clean_sql, re.IGNORECASE)
        if marker_match:
            before = clean_sql[:marker_match.start()].rstrip()
            after = clean_sql[marker_match.start():].lstrip()
            return f"{before} LIMIT {max_limit} {after}"
    return f"{clean_sql} LIMIT {max_limit}"


def strip_sql_fence(raw_sql: str) -> str:
    if not raw_sql:
        return ""
    return re.sub(r'```sql\\n?|```', '', raw_sql, flags=re.IGNORECASE).strip()


def review_sql_syntax_with_llm(client: OpenAI, model: str, sql: str, dialect: str = "mysql") -> dict:
    """由大模型进行 SQL 语法审查，必要时返回修正 SQL。"""
    review_prompt = f"""
你是资深 SQL 审查专家。请对以下 SQL 进行语法与可执行性审查。

要求：
1. 仅检查语法、字段引用合理性、括号/引号/别名等问题，不要改变业务语义。
2. 如果 SQL 有问题，请在尽量不改业务语义前提下修复。
3. 最终只输出 JSON，不要输出任何解释性文字。

输出格式：
{{
  "passed": true/false,
  "sql": "修正后的SQL或原SQL",
  "reason": "简短原因"
}}

方言：{dialect}
待审查 SQL：
{sql}
"""

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": review_prompt}],
            temperature=0
        )
        content = (resp.choices[0].message.content or "").strip()
        json_match = re.search(r'\{.*\}', content, re.DOTALL)
        if not json_match:
            return {"passed": False, "sql": sql, "reason": "语法审查返回非 JSON"}

        payload = json.loads(json_match.group())
        reviewed_sql = strip_sql_fence(payload.get("sql") or sql)
        if not reviewed_sql:
            reviewed_sql = sql

        passed = payload.get("passed", False)
        if isinstance(passed, str):
            passed = passed.strip().lower() in ["true", "1", "yes", "ok"]

        reason = str(payload.get("reason") or "")

        # 兼容大模型"语法可通过但建议修正"的矛盾表达，避免误拦截可执行 SQL。
        if not passed and reason and ("不影响语法通过" in reason or "语法通过" in reason):
            passed = True

        # 二次兜底：只要 SQL 能被解析器解析，则视为语法层通过。
        if not passed:
            try:
                sqlglot.parse_one(reviewed_sql, read=dialect)
                passed = True
                if reason:
                    reason = f"{reason}；本地解析器校验可通过"
                else:
                    reason = "本地解析器校验可通过"
            except Exception:
                pass

        return {"passed": bool(passed), "sql": reviewed_sql, "reason": reason}
    except Exception as e:
        return {"passed": False, "sql": sql, "reason": f"语法审查异常: {str(e)}"}


def extract_forced_table_candidates(docs: list[str]) -> set[str]:
    """从命中的业务规则文档中提取"必须/只能使用"的表名候选。"""
    if not docs:
        return set()

    forced_tables = set()
    strong_rule_pattern = re.compile(r"(必须|只能|务必|一律|严禁|仅可|不得)")
    table_token_pattern = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`|([A-Za-z_][A-Za-z0-9_]*)\s*表")

    for raw_doc in docs:
        doc = (raw_doc or "").strip()
        if not doc:
            continue

        if not strong_rule_pattern.search(doc):
            continue

        for m in table_token_pattern.finditer(doc):
            table_name = (m.group(1) or m.group(2) or "").strip()
            if not table_name:
                continue
            # 过滤显然不是物理表名的中文词，优先保留字母/下划线风格库表名
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table_name):
                continue
            forced_tables.add(table_name.lower())

    return forced_tables


def extract_sql_table_names(sql: str) -> set[str]:
    """从 SQL 中提取实际引用的表名（不含别名）。"""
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

    # AST 解析失败时降级：使用 FROM/JOIN 兜底提取
    for m in re.finditer(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)", sql, flags=re.IGNORECASE):
        table_name = (m.group(1) or "").strip()
        if table_name:
            names.add(table_name.lower())
    return names


def _build_query_match_terms(query: str) -> set[str]:
    """构造用于规则重排的查询关键词（中英文混合）。"""
    text = (query or "").strip().lower()
    if not text:
        return set()

    stop_terms = {
        "请", "帮我", "帮忙", "查询", "统计", "分析", "当前", "现在", "一下", "一下子",
        "数据", "情况", "是什么", "多少", "请问", "给我", "看看"
    }

    terms = set()

    # 英文/数字词（含下划线）
    for token in re.findall(r"[a-z0-9_]{2,}", text):
        terms.add(token)

    # 中文连续片段
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if chunk not in stop_terms:
            terms.add(chunk)

        # 追加 2~4 字短词，提升中文匹配召回
        max_n = min(4, len(chunk))
        for n in range(2, max_n + 1):
            for i in range(0, len(chunk) - n + 1):
                sub = chunk[i:i + n]
                if sub not in stop_terms:
                    terms.add(sub)

    return terms


def filter_rule_docs_by_relevance(query: str, docs: list[str], max_items: int = 6) -> list[str]:
    """按问题相关性过滤业务规则，避免无关全局规则污染 SQL 生成。"""
    if not docs:
        return []

    terms = _build_query_match_terms(query)
    if not terms:
        return docs[:max_items]

    scored = []
    for doc in docs:
        raw_doc = (doc or "").strip()
        if not raw_doc:
            continue

        normalized_doc = raw_doc.lower()
        score = 0
        for term in terms:
            if term and term in normalized_doc:
                score += len(term)

        # 对"全局架构/泛规则"做轻微降权，减少无关大块文本挤占窗口
        if "全局架构" in raw_doc:
            score -= 2
        if "数据表规则" in raw_doc:
            score -= 1

        scored.append((score, raw_doc))

    scored.sort(key=lambda x: x[0], reverse=True)
    filtered = [doc for score, doc in scored if score >= 3][:max_items]

    # 若全部低分，宁缺毋滥，避免将不相关规则误当作命中规则
    return filtered


def _keyword_score_doc(terms: set[str], doc: str) -> int:
    if not terms or not doc:
        return 0
    normalized_doc = doc.lower()
    score = 0
    for term in terms:
        if not term:
            continue
        hit_count = normalized_doc.count(term)
        if hit_count > 0:
            score += len(term) * hit_count
    return score


def _filter_rule_docs_by_scope(docs: list[str], username: str) -> list[str]:
    valid_docs = []
    for d in docs or []:
        text = (d or "").strip()
        if not text:
            continue
        if text.startswith(f"[USER:{username}]"):
            valid_docs.append(text)
        elif text.startswith("[GLOBAL]"):
            valid_docs.append(text)
        elif not text.startswith("[USER:"):
            valid_docs.append(text)
    return valid_docs


def _load_keyword_docs_from_training_data(tenant_vn, username: str) -> list[str]:
    """从训练库读取 documentation 文档，作为关键词召回候选池。"""
    try:
        td = tenant_vn.get_training_data()
        if td is None or td.empty:
            return []

        if 'training_data_type' in td.columns:
            td = td[td['training_data_type'] == 'documentation']
        if td is None or td.empty or 'content' not in td.columns:
            return []

        raw_docs = [str(x).strip() for x in td['content'].tolist() if str(x).strip()]
        return _filter_rule_docs_by_scope(raw_docs, username)
    except Exception:
        return []


def hybrid_retrieve_rule_docs(
    query: str,
    vector_docs: list[str],
    keyword_corpus_docs: list[str],
    max_items: int = 8
) -> list[str]:
    """混合检索：向量召回 + 关键词召回，并统一重排序。"""
    terms = _build_query_match_terms(query)

    # 关键词召回候选（从完整文档池中选 top）
    keyword_candidates_scored = []
    for doc in keyword_corpus_docs or []:
        score = _keyword_score_doc(terms, doc)
        if score > 0:
            keyword_candidates_scored.append((score, doc))
    keyword_candidates_scored.sort(key=lambda x: x[0], reverse=True)
    keyword_candidates = [d for _, d in keyword_candidates_scored[: max_items * 3]]

    vector_set = set(vector_docs or [])
    keyword_set = set(keyword_candidates)

    merged_docs = []
    seen = set()
    for doc in (vector_docs or []) + keyword_candidates:
        if doc not in seen:
            seen.add(doc)
            merged_docs.append(doc)

    reranked = []
    for doc in merged_docs:
        lexical_score = _keyword_score_doc(terms, doc)
        score = lexical_score
        if doc in vector_set:
            score += 8
        if doc in keyword_set:
            score += 4
        if doc.startswith("[USER:"):
            score += 2
        if "全局架构" in doc:
            score -= 2
        if "数据表规则" in doc:
            score -= 1
        reranked.append((score, doc))

    reranked.sort(key=lambda x: x[0], reverse=True)
    filtered = [doc for score, doc in reranked if score >= 3][:max_items]
    return filtered


# =====================================================================
#  共享 SQL 生成管线 — 供 ask_database 和复杂管线共同调用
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
) -> dict:
    """
    核心 SQL 生成管线：多轮 LLM 调用 → think 标签提取 → SQL 提取
    → 语法审查 → 安全检查 → 隔离注入 → 执行

    返回：
    {
        "sql": str | None,
        "data": list[dict] | None,
        "chart_suggestion": str,
        "thought_process": str,
        "error": str | None,
        "token_usage": {"user": int, "ai": int},
        "is_pseudo_sql": bool,
        "pseudo_message": str | None,
    }
    """
    thought_process = ""
    clean_sql = pre_generated_sql
    safe_sql = None
    df = None
    last_failure_reason = ""

    for round_no in range(1, max_rounds + 1):
        round_hint = ""
        if last_failure_reason:
            round_hint = (
                "\n\n【上一轮失败原因（请据此修复 SQL）】\n"
                f"{last_failure_reason}\n"
                "请输出一条可直接执行的 SQL（仅 SQL，不要解释）。"
            )

        if clean_sql and pre_generated_sql:
            # 缓存命中：直接使用缓存 SQL（仅首轮有效，失败后走 LLM 生成）
            raw_sql = clean_sql
            clean_sql = None
            pre_generated_sql = None
        else:
            task_query = full_prompt + round_hint
            try:
                resp = llm_client.chat.completions.create(
                    model=llm_model,
                    messages=[{"role": "user", "content": task_query}],
                    temperature=temperature,
                )
                raw_response = resp.choices[0].message.content

                # 1. 提取 think 标签
                thought_match = re.search(r'<think>(.*?)</think>', raw_response, re.DOTALL | re.IGNORECASE)
                if thought_match:
                    new_thought = thought_match.group(1).strip()
                    if new_thought:
                        thought_process = (
                            thought_process + f"\n\n[第 {round_no} 轮纠错思考]:\n{new_thought}"
                            if thought_process else new_thought
                        )

                # 2. 剥离 think 标签
                sql_content = re.sub(r'(?:/\*\s*)?<think>.*?</think>(?:\s*\*/)?', '', raw_response, flags=re.DOTALL | re.IGNORECASE)

                # 3. 提取 SQL 代码块
                sql_match = re.search(r'```[a-zA-Z]*\n(.*?)```', sql_content, re.DOTALL)
                if sql_match:
                    raw_sql = sql_match.group(1).strip()
                else:
                    raw_sql = sql_content.replace('```', '').strip()

            except Exception as e:
                last_failure_reason = f"大模型 API 请求失败: {str(e)}"
                continue

        # CLARIFY / CHAT / ERROR 伪 SQL 拦截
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
                    "token_usage": {"user": 0, "ai": 0},
                    "is_pseudo_sql": False,
                    "pseudo_message": None,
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
                "error": f"⚠️ 触发 AI 拦截与反问: {pseudo_msg}",
                "token_usage": {"user": 0, "ai": 0},
                "is_pseudo_sql": True,
                "pseudo_message": pseudo_msg,
            }

        clean_sql = strip_sql_fence(raw_sql)
        sql_for_check = re.sub(r'--.*?\n|/\*.*?\*/', '', clean_sql, flags=re.DOTALL).strip()
        if not re.match(r'^(SELECT|WITH)\b', sql_for_check, re.IGNORECASE) or "无法生成" in clean_sql or "抱歉" in clean_sql:
            last_failure_reason = f"第 {round_no} 轮生成的 SQL 不可执行: {clean_sql[:200]}"
            continue

        # 语法审查
        syntax_review = review_sql_syntax_with_llm(
            client=llm_client,
            model=llm_model,
            sql=clean_sql,
            dialect=dialect,
        )
        if not syntax_review.get("passed"):
            last_failure_reason = f"第 {round_no} 轮语法审查未通过: {syntax_review.get('reason', '未知原因')}"
            clean_sql = syntax_review.get("sql", clean_sql)
            continue

        clean_sql = syntax_review.get("sql", clean_sql)

        # 安全检查
        if not tenant_vn.is_sql_safe(clean_sql):
            last_failure_reason = f"第 {round_no} 轮 SQL 触发安全规则（包含危险关键词）"
            continue

        # 规则表名校验
        if forced_table_candidates:
            sql_tables = extract_sql_table_names(clean_sql)
            if sql_tables and forced_table_candidates.isdisjoint(sql_tables):
                last_failure_reason = (
                    f"第 {round_no} 轮违反业务规则：SQL 使用表 {sorted(sql_tables)}，"
                    f"但命中规则要求优先使用 {sorted(forced_table_candidates)}"
                )
                continue

        # AST 隔离注入
        if enable_isolation_injection and isolation_customer_id:
            fixed_sql = auto_inject_tenant_isolation(clean_sql, str(isolation_customer_id), dialect=dialect)
            if fixed_sql and str(isolation_customer_id) in fixed_sql:
                clean_sql = fixed_sql
            else:
                last_failure_reason = f"第 {round_no} 轮越权风险：隔离注入失败，已物理拦截。"
                continue

        # 执行
        try:
            safe_sql = enforce_sql_limit(clean_sql, max_limit=max_limit, dialect=dialect)
            future = SQL_EXECUTOR.submit(tenant_vn.run_sql, safe_sql)
            df = future.result(timeout=timeout_sec)
            break
        except concurrent.futures.TimeoutError:
            last_failure_reason = f"第 {round_no} 轮执行超时（{timeout_sec}s）"
            continue
        except Exception as exec_err:
            last_failure_reason = f"第 {round_no} 轮执行失败: {str(exec_err)}"
            continue

    # 结果处理
    if df is None:
        return {
            "sql": safe_sql or clean_sql,
            "data": [],
            "chart_suggestion": "text_only",
            "thought_process": thought_process,
            "error": last_failure_reason or f"所有 {max_rounds} 轮均失败",
            "token_usage": {"user": 0, "ai": 0},
            "is_pseudo_sql": False,
            "pseudo_message": None,
        }

    df = df.replace({float('nan'): None})
    json_data = df.to_dict(orient='records')

    # 图表建议（启发式）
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
        "token_usage": {"user": 0, "ai": 0},
        "is_pseudo_sql": False,
        "pseudo_message": None,
    }


@router.post("/api/ask")
async def ask_database(request: AskRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    queue = asyncio.Queue()
    loop = asyncio.get_event_loop()

    def emit_threadsafe(stage, msg):
        """供后台线程调用的线程安全版本（complex engine 的 on_progress）"""
        loop.call_soon_threadsafe(queue.put_nowait, {"type": "progress", "stage": stage, "msg": msg})

    async def emit_progress(stage, msg):
        """供事件循环内调用的异步版本，立即推送并让出控制权"""
        queue.put_nowait({"type": "progress", "stage": stage, "msg": msg})
        await asyncio.sleep(0)

    async def emit_done(data):
        queue.put_nowait({"type": "done", "data": data})
        await asyncio.sleep(0)

    async def emit_error(msg):
        queue.put_nowait({"type": "error", "msg": msg})
        await asyncio.sleep(0)

    async def _run_impl():
        request_start_time = time.time()
        matched_rule_docs = []
        similar_items = []
        sql_generation_prompt = ""

        def add_total_elapsed(payload: dict):
            payload["total_elapsed_time"] = round(time.time() - request_start_time, 4)
            payload["matched_rules"] = matched_rule_docs
            payload["matched_experiences"] = similar_items
            payload["sql_generation_prompt"] = sql_generation_prompt
            return payload

        tenant_id = current_user["tenant_id"]
        username = current_user["username"]

        # 从数据库中读取该企业的大模型配置
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        tenant_settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
        
        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")

        target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
        user_bubble_tokens = get_token_count(request.query, target_llm["model"])
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        if not target_llm:
            raise HTTPException(status_code=400, detail="系统未配置可用大模型，请联系管理员。")

        new_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])

        tenant_vn = app_state.get_vn(tenant_id)
        tenant_vn.client = new_client
        tenant_vn.model = target_llm["model"]
        tenant_vn.config['model'] = target_llm["model"]
        tenant_vn.config['temperature'] = float(tenant_settings.get("temperature", 0.1))
        tenant_vn.temperature = float(tenant_settings.get("temperature", 0.1))

        active_db_type = app_state.active_db_types.get(tenant_id, "mysql") 
        tenant_vn.dialect = active_db_type
        tenant_vn.config['dialect'] = active_db_type
        
        # 强约束：隔离值始终与 Tenant ID 对齐
        normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
        if normalized_customer_id:
            tenant_vn.config['isolation_customer_id'] = normalized_customer_id
            tenant_vn.isolation_customer_id = normalized_customer_id
            tenant_vn.config['isolation_field_name'] = 'CustomerId'
            tenant_vn.isolation_field_name = 'CustomerId'
            print(f"[数据隔离] 已为租户 {tenant_id} 准备底层安全网关，拦截条件：CustomerId = {normalized_customer_id}")

        active_db_name = app_state.active_db_names.get(tenant_id, "")
        selected_llm_id = request.llm_id or default_id or target_llm.get("id", "")
        

        context_lines = []
        for m in request.history[-tenant_settings.get("context_len", 4):]:
            if m.get('role') == 'user':
                context_lines.append(f"用户提问: {m.get('content', '')}")
            elif m.get('role') == 'system' and m.get('sql'):
                context_lines.append(f"AI上一次生成的SQL: {m.get('sql')}")

        context_str = "【历史对话上下文】\n" + "\n".join(context_lines) + "\n================\n" if context_lines else ""
        
        feedback_instruction = build_feedback_instruction(username) 

        # ======  新增：多轮对话大模型意图重写 (LLM Query Rewriting)  ======
        actual_search_query = request.query
        
        if request.history:
            rewrite_prompt = f"""
            你是一个底层的搜索意图重写引擎。
            请根据用户的【历史对话上下文】，判断用户的【最新提问】是否省略了主语、指标名称或前提条件。
            - 如果省略了（例如只回答了时间、地点，或说了"那如果是今年呢"）：请结合上下文，把【最新提问】重写为一个完整、独立、可以直接去数据库检索的句子。
            - 如果没有省略（即最新提问是一个全新的独立话题）：请直接原样输出【最新提问】。
            
            【历史对话上下文】
            {context_str}
            
            【最新提问】：{request.query}
            
            要求：只输出最终重写后的一个句子，绝对不要包含任何解释、分析，不要带引号。
            """
            try:
                # 强制 temperature=0 保证输出最确定的重写结果
                rewrite_res = new_client.chat.completions.create(
                    model=target_llm["model"],
                    messages=[{"role": "user", "content": rewrite_prompt}],
                    temperature=0.0
                )
                actual_search_query = rewrite_res.choices[0].message.content.strip()
                print(f"🔄 [多轮对话大模型重写] 原提问: '{request.query}' -> 重写后: '{actual_search_query}'")
            except Exception as e:
                print(f"⚠️ [大模型重写意图失败] 降级使用原提问: {e}")
                actual_search_query = request.query
        # ======  插入结束  ======

        question_cache_key = build_question_cache_key(
            tenant_id=tenant_id,
            db_name=active_db_name,
            llm_id=selected_llm_id,
            question=actual_search_query
        )
        
        original_get_docs = tenant_vn.get_related_documentation
        keyword_docs_cache = None
        
        def filtered_get_docs(*args, **kwargs):
            nonlocal keyword_docs_cache

            raw_docs = original_get_docs(*args, **kwargs) or []
            valid_vector_docs = _filter_rule_docs_by_scope(raw_docs, username)

            question = kwargs.get("question")
            if question is None and args:
                question = args[0]

            if keyword_docs_cache is None:
                keyword_docs_cache = _load_keyword_docs_from_training_data(tenant_vn, username)

            filtered_docs = hybrid_retrieve_rule_docs(
                query=question or "",
                vector_docs=valid_vector_docs,
                keyword_corpus_docs=keyword_docs_cache,
                max_items=8
            )
            return filtered_docs
            
        try:
            tenant_vn.get_related_documentation = filtered_get_docs

            matched_rule_docs = tenant_vn.get_related_documentation(question=actual_search_query) or []
            forced_table_candidates = set()
            if ENABLE_RULE_STRICT_TABLE_CHECK:
                forced_table_candidates = extract_forced_table_candidates(matched_rule_docs)
                if forced_table_candidates:
                    print(f"[规则约束] 命中强规则候选表: {sorted(forced_table_candidates)}")

            matched_rules_prompt = ""
            if matched_rule_docs:
                top_prompt_rules = matched_rule_docs[:3]
                rules_text = "\n".join([f"{i+1}. {d}" for i, d in enumerate(top_prompt_rules)])
                matched_rules_prompt = (
                    "\n【命中业务规则（Top 3，按相关性重排，必须优先遵守）】\n"
                    f"{rules_text}\n"
                )


            dialect_rule = ""
            if active_db_type == "mysql":
                dialect_rule = """
            - 【MySQL 5.7 限制】：你当前连接的是 MySQL 低版本，【绝对禁止】使用 CTE (WITH 语句) 以及 LAG、LEAD、OVER、PARTITION BY、RANK 等任何窗口函数！请务必使用传统的 LEFT JOIN 或子查询来实现。
                """
            elif active_db_type == "clickhouse":
                dialect_rule = """
            - 【ClickHouse 语法红线】：你当前连接的是 ClickHouse 分析型数据库，必须严格遵守以下语法：
              a. 绝不可使用 MySQL 特有的 `DATE_SUB` 或 `DATEDIFF`，必须替换为 `subtractDays(now(), X)`、`dateDiff('day', A, B)`。
              b. 如果进行多表 JOIN，由于分布式架构，请务必在 SQL 末尾加上 `SETTINGS distributed_product_mode = 'allow'`。
              c. 完美支持窗口函数 `ROW_NUMBER()` 等，可以自由使用。
              d. 使用 `UNION ALL` 代替 `UNION`。
                """

            domain_prompt = """
            【蜂铃系统专属业务逻辑防坑指南（极其重要）】
            1. 活动参与有效性：只要查询涉及到 `afe_activity_record`，必须强制追加条件：`(IsRebate = 0 OR IsRebate IS NULL)` 过滤返利。
            2. ParticipantId 陷阱：只有当 `afe_activity` 表的 `SuitableTarget = 'Customer'` 时，`ParticipantId` 才是会员ID (`mka_memberses.Id`)。如果是其他角色，绝不可关联会员表！
            3. 首购判定红线：判断首购【绝对禁止】使用扫码表或活动表（系统没有 IsFirstBuy 字段）。首购时间必须且只能通过 `fls_firstbuy_member` 表的 `MIN(CreatedAt)` 聚合得出！
            4. 积分与余额口径：计算会员可用积分余额必须使用主表 `TotalPoints - UsePoints`。统计积分增减【次数】时，去 `mka_integraldetails` 表按 `PointType` (0=收入, 1=支出) 统计，绝不能用积分流水去累加算余额！
            5. 【复杂嵌套与别名红线】：当你需要使用 UNION ALL 将多张表合并为一个派生表（Subquery）时，在最外层的 SELECT 或 WHERE 中，【绝对禁止】再使用底层物理表的别名（如 i.UserId 或 a.ParticipantId），你必须直接使用派生表向外暴露的字段名！
            """

            isolation_prompt = f"""
            【数据物理隔离红线（最高优先级）】
            当前提问的用户属于企业租户标识：'{normalized_customer_id}'。
            为了防止数据越权泄露，你生成的 SQL 中，只要查询的主体业务表中包含企业区分字段（通常为 CustomerId），你【必须强制】加入过滤条件：
            `CustomerId = '{normalized_customer_id}'`
            
            🚨 致命错误规避指南（子查询与 OR 逻辑）：
            1. 子查询防丢列：如果执行多表 JOIN 或子查询，请务必将租户隔离条件（`CustomerId = '{normalized_customer_id}'`）直接写在该实体表【最内层的子查询 WHERE 条件中】，而不是最外层！否则会引发 Unknown column 报错。
            2. 逻辑优先级陷阱：如果你的 WHERE 语句中包含 `OR` 逻辑，【必须】使用括号 `( )` 将业务条件严格包裹，防止 `OR` 击穿 `AND CustomerId = ...` 的安全隔离防线！
            """

            clarify_instruction = f"""
            {isolation_prompt}
            {domain_prompt}

            【智能意图路由与反脑补指令 - 极度重要】
            1. SQL生成绝对优先：如果用户的提问包含"查询"、"统计"、"计算"、"分布情况"、"排名"、"对比"等，不管问题多长、多复杂，这都是一个标准的数据库查询请求，你【必须】正常生成可执行的 SQL！
            2. 拒绝无数据的小作文：【仅当】用户明确使用诸如"根据上方数据写报告"、"总结一下刚才的结果"、"深度分析上面表格文字"等词汇时，你才允许输出伪 SQL 进行引导：
               SELECT 'CHAT: 📊 为了保证分析的深度与准确性，请您点击该数据卡片右上角的【✨ AI 深度分析】按钮，系统会将数据全量喂给专门的分析引擎为您出具报告。'
            3. 词义字面映射：提问中如果存在可以通过数据库表结构(Schema)推导的词，请直接生成正常 SQL，绝对不要反问！
            4. 抽象指标拦截（最高优先级）：当提问中包含【极度抽象的业务评价指标（如：流失、活跃、沉睡、高价值等）】，且你在下方的业务规则字典中找不到它的计算公式，或者缺乏具体的数值定义（例如：到底多少天没购买才算"流失"？）时，你【必须强制】输出伪 SQL 反问其业务定义。
               格式示例：SELECT 'CLARIFY: 📊 请问您对【该指标】的准确业务定义是什么？（例如：超过90天未购买、积分大于5000等）'
            5. 规则优先级：带有 [USER:{username}] 的个人规则优先级绝对高于 [GLOBAL] 全局规则！
            6. 触发警报：当且仅当满足第 4 条时，强制输出伪 SQL：
               SELECT 'CLARIFY: 请问您对【该抽象指标】的准确定义是什么？'
            7. 【时间参数缺失反问】：如果用户查询的是高复杂度的业务指标（如复购、首购），且参考规则明确要求时间过滤，但在用户的提问中【完全没有包含】任何时间限制时，才允许反问时间。
               ⚠️ 绝对红线：如果用户的提问中【已经包含】了明确的时间词汇（如：近一个月、今年、所有历史等），你【绝对禁止】触发此条时间反问！如果此时你依然觉得缺少信息，请回头检查是否应该触发第 4 条（抽象指标拦截）去询问业务定义！
            
            【深度思考指令（Chain of Thought）- 极度重要】
            在生成最终的 SQL 之前，你【必须】对问题进行深度拆解，并将思考过程严格包裹在 <think> 和 </think> 标签之内。
            【🚨目标受众要求】：你的思考过程将展示给【完全不懂 SQL 的业务和运营人员】看！因此，你必须用大白话解释你的取数逻辑，让他们能判断你是否算对了账。
            
            你的思考必须严格包含以下三个结构：
            1. 业务意图翻译：用一句话的大白话解释你理解的查询目标，如果有业务专有名词（如"召回"、"高价值"、"沉默会员"等），请给出你理解的业务定义，如果你不明确定义，请参考【智能意图路由与反脑补指令 - 极度重要】第4条。
            2. 白话取数步骤（给业务看）：用普通人能听懂的语言，分步描述你打算怎么筛选、怎么计算。
               - 正面示范："第一步：先找出近一年所有的消费记录，并剔除掉虚假的返利数据；第二步：按人头合并，找出购买过2次以上的会员..."
               - 反面示范（严禁）：绝对不要在这里出现"LEFT JOIN"、"GROUP BY"、"mka_xxx表"等技术词汇！
            3. 底层技术映射（附注）：在解释完业务逻辑后，简要附上对应的物理表名和核心过滤条件，供技术人员核对。
            
            输出格式必须严格如下：
            <think>
            1. 业务意图：...
            2. 取数步骤：
               - 第一步：...
               - 第二步：...
            3. 技术映射：...
            </think>
            ```sql
            SELECT ...
            ```

            【SQL 语法与图表渲染极度严格限制（防崩溃）】
            无论用户问什么，当你生成真实 SQL 时必须遵守：
            {dialect_rule}
            - 【单一指标原则】：为了让前端图表能够完美渲染，在生成 SQL 时，请尽量只 SELECT 1 个核心数值指标（加 1 到 2 个分类维度）。绝对不要在同一个 SQL 里同时查多个量纲不同的数值（如同时查人数和金额），这会导致画图失败！
            - 【聚合嵌套红线】：当你需要统计"满足某类聚合特征的对象总数"时，【绝对禁止】在同一层 SELECT 中同时使用 COUNT(DISTINCT 对象) 和 HAVING 聚合特征！你【必须】使用嵌套结构：内层子查询负责 GROUP BY 和 HAVING 筛选，最外层主查询负责 COUNT 总计。
            - 【全局衍生指标换算铁律】：如果查询"占比"、"比例"、"某某率"，你【必须】自己在 SQL 中进行除法运算！
               a. 必须合并为单列输出，使用格式 `ROUND(分子 / 分母, 4) AS 指标名`。
               b. 【绝对禁止】在 SQL 中乘以 100！必须保留 4 位小数（例如 0.0002 代表 0.02%），若你在 SQL 中乘 100 会导致图表数据放大一百倍的严重错误！
            """

            # domain_prompt = """
            # 【蜂铃系统专属业务逻辑防坑指南（极其重要）】
            # 1. 活动参与有效性：只要查询涉及到 `afe_activity_record`，必须强制追加条件：`(IsRebate = 0 OR IsRebate IS NULL)` 过滤返利。
            # 2. ParticipantId 陷阱：只有当 `afe_activity` 表的 `SuitableTarget = 'Customer'` 时，`ParticipantId` 才是会员ID (`mka_memberses.Id`)。如果是其他角色，绝不可关联会员表！
            # 3. 首购判定红线：判断首购【绝对禁止】使用扫码表或活动表（系统没有 IsFirstBuy 字段）。首购时间必须且只能通过 `fls_firstbuy_member` 表的 `MIN(CreatedAt)` 聚合得出！
            # 4. 积分与余额口径：计算会员可用积分余额必须使用主表 `TotalPoints - UsePoints`。统计积分增减【次数】时，去 `mka_integraldetails` 表按 `PointType` (0=收入, 1=支出) 统计，绝不能用积分流水去累加算余额！
            # 5. 【复杂嵌套与别名红线】：当你需要使用 UNION ALL 将多张表（如积分表和活动表）合并为一个派生表（Subquery）时，在最外层的 SELECT 或 WHERE 中，【绝对禁止】再使用底层物理表的别名（如 i.UserId 或 a.ParticipantId），你必须直接使用派生表向外暴露的字段名！
            # """

            # isolation_prompt = f"""
            # 【数据物理隔离红线（最高优先级）】
            # 当前提问的用户属于企业租户标识：'{normalized_customer_id}'。
            # 为了防止数据越权泄露，你生成的 SQL 中，只要查询的主体业务表中包含企业区分字段（通常为 CustomerId），你【必须强制】加入过滤条件：
            # `CustomerId = '{normalized_customer_id}'`
            
            # 🚨 致命错误规避指南（子查询与 OR 逻辑）：
            # 1. 子查询防丢列：如果执行多表 JOIN 或子查询，请务必将租户隔离条件（`CustomerId = '{normalized_customer_id}'`）直接写在该实体表【最内层的子查询 WHERE 条件中】，而不是最外层！否则会引发 Unknown column 报错。
            # 2. 逻辑优先级陷阱：如果你的 WHERE 语句中包含 `OR` 逻辑，【必须】使用括号 `( )` 将业务条件严格包裹，防止 `OR` 击穿 `AND CustomerId = ...` 的安全隔离防线！
            # """

            # clarify_instruction = f"""
            # {isolation_prompt}
            # {domain_prompt}

            # 【智能意图路由与反脑补指令 - 极度重要】
            # 1. SQL生成绝对优先：如果用户的提问包含"查询"、"统计"、"计算"、"分布情况"、"排名"、"对比"等，不管问题多长、多复杂，这都是一个标准的数据库查询请求，你【必须】正常生成可执行的 SQL！
            # 2. 拒绝无数据的小作文：【仅当】用户明确使用诸如"根据上方数据写报告"、"总结一下刚才的结果"、"深度分析上面表格文字"等词汇时，你才允许输出伪 SQL 进行引导：
            #    SELECT 'CHAT: 📊 为了保证分析的深度与准确性，请您点击该数据卡片右上角的【✨ AI 深度分析】按钮，系统会将数据全量喂给专门的分析引擎为您出具报告。'
            # 3. 词义字面映射：提问中如果存在可以通过数据库表结构(Schema)推导的词，请直接生成正常 SQL，绝对不要反问！
            # 4. 抽象指标拦截（最高优先级）：当提问中包含【极度抽象的业务评价指标（如：流失、活跃、沉睡、高价值等）】，且你在下方的业务规则字典中找不到它的计算公式，或者缺乏具体的数值定义（例如：到底多少天没购买才算"流失"？）时，你【必须强制】输出伪 SQL 反问其业务定义。
            #    格式示例：SELECT 'CLARIFY: 📊 请问您对【该指标】的准确业务定义是什么？（例如：超过90天未购买、积分大于5000等）'
            # 5. 规则优先级：带有 [USER:{username}] 的个人规则优先级绝对高于 [GLOBAL] 全局规则！
            # 6. 触发警报：当且仅当满足第 4 条时，强制输出伪 SQL：
            #    SELECT 'CLARIFY: 请问您对【该抽象指标】的准确定义是什么？'
            # 7. 【时间参数缺失反问】：如果用户查询的是高复杂度的业务指标（如复购、首购），且参考规则明确要求时间过滤，但在用户的提问中【完全没有包含】任何时间限制时，才允许反问时间。
            #    ⚠️ 绝对红线：如果用户的提问中【已经包含】了明确的时间词汇（如：近一个月、今年、所有历史等），你【绝对禁止】触发此条时间反问！如果此时你依然觉得缺少信息，请回头检查是否应该触发第 4 条（抽象指标拦截）去询问业务定义！
            
            # 【深度思考指令（Chain of Thought）- 极度重要】
            # 在生成最终的 SQL 之前，你【必须】对问题进行深度拆解，并将思考过程严格包裹在 <think> 和 </think> 标签之内。
            # 【🚨目标受众要求】：你的思考过程将展示给【完全不懂 SQL 的业务和运营人员】看！因此，你必须用大白话解释你的取数逻辑，让他们能判断你是否算对了账。
            
            # 你的思考必须严格包含以下三个结构：
            # 1. 业务意图翻译：用一句话的大白话解释你理解的查询目标，如果有业务专有名词（如"召回"、"高价值"、"沉默会员"等），请给出你理解的业务定义，如果你不明确定义，请参考【智能意图路由与反脑补指令 - 极度重要】第4条。
            # 2. 白话取数步骤（给业务看）：用普通人能听懂的语言，分步描述你打算怎么筛选、怎么计算。
            #    - 正面示范："第一步：先找出近一年所有的消费记录，并剔除掉虚假的返利数据；第二步：按人头合并，找出购买过2次以上的会员..."
            #    - 反面示范（严禁）：绝对不要在这里出现"LEFT JOIN"、"GROUP BY"、"mka_xxx表"等技术词汇！
            # 3. 底层技术映射（附注）：在解释完业务逻辑后，简要附上对应的物理表名和核心过滤条件，供技术人员核对。
            
            # 输出格式必须严格如下：
            # <think>
            # 1. 业务意图：...
            # 2. 取数步骤：
            #    - 第一步：...
            #    - 第二步：...
            # 3. 技术映射：...
            # </think>
            # ```sql
            # SELECT ...
            # ```

            # 【SQL 语法与图表渲染极度严格限制（防崩溃）】
            # 无论用户问什么，当你生成真实 SQL 时必须遵守：
            # 1. 如果当前使用的是 MySQL 数据库，请你【必须】假设其为低版本（MySQL 5.7）。【绝对禁止】使用 LAG、LEAD、OVER、PARTITION BY、RANK 等任何窗口函数！如果涉及同环比或排名，请务必使用传统的 LEFT JOIN 自身表或子查询来实现！
            # 2. 【单一指标原则】：为了让前端图表能够完美渲染，在生成 SQL 时，请尽量只 SELECT 1 个核心数值指标（加 1 到 2 个分类维度）。绝对不要在同一个 SQL 里同时查多个量纲不同的数值（如同时查人数和金额），这会导致画图失败！
            # 3. 【聚合嵌套红线（Aggregate Nesting Rule）】：当你需要统计**"满足某类聚合特征的对象总数"**（例如："参与次数大于2的会员数"、"购买金额超千元的门店数"等）时，【绝对禁止】在同一层 SELECT 中同时使用 COUNT(DISTINCT 对象) 和 HAVING 聚合特征！你【必须】使用嵌套结构：内层子查询负责 GROUP BY 和 HAVING 筛选出符合条件的对象集合，最外层主查询只负责对该集合进行 COUNT 总计。
            # 4. 【全局衍生指标（占比/率）换算铁律】：如果用户的提问是查询"占比"、"比例"、"某某率"（如异常占比、退货率等），而参考业务规则中只提供了基础的次数/人数查询，你【必须】自己在 SQL 中进行除法运算！
            #    - 规则 A：必须合并为单列输出，使用格式 `ROUND(分子 / 分母, 4) AS 指标名`。
            #    - 规则 B：【绝对禁止】在 SQL 中乘以 100！必须保留 4 位小数（例如 0.0002 代表 0.02%），百分号的换算将由前端图表自动完成，若你在 SQL 中乘 100 会导致数据放大一百倍的严重错误！
            # """

            related_ddl = tenant_vn.get_related_ddl(actual_search_query)
            ddl_reminder = f"\n【当前任务涉及的表结构参考】\n{related_ddl}\n" if related_ddl else ""

            final_query = (
                f"{ddl_reminder}\n"
                f"{matched_rules_prompt}\n"
                f"{clarify_instruction}\n"
                f"{feedback_instruction}\n\n"
                f"{context_str}\n"
                f"基于上述信息，请回答当前最新问题: {actual_search_query}"
            )

            # 将完整 Prompt 存入，供前端展示（复杂/简单路径均可用）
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
                    )
                    complex_result = await asyncio.to_thread(
                        engine.run, actual_search_query, context_str, related_ddl or "",
                        matched_rules_text=matched_rules_prompt,
                        on_progress=emit_threadsafe,
                    )

                    if complex_result.get("mode") == "complex":
                        sub_results = complex_result["sub_results"]
                        print(f"[Complex] 管线完成，返回 {len(sub_results)} 个子结果")

                        success_count = sum(1 for r in sub_results if not r.error)
                        fail_count = sum(1 for r in sub_results if r.error)
                        msg = f"✅ 系统已自动拆解为 {len(sub_results)} 个子查询并分别执行，返回了各维度数据。"
                        if fail_count > 0:
                            msg += f"\n\n> ⚠️ {fail_count} 个子查询执行失败，{success_count} 个成功。点击「AI深度分析」按钮可查看详细分析报告。"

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
                            )
                        except Exception as log_err:
                            print(f"[Complex] 审计日志异常: {log_err}")

                        total_ai_tokens = sum((r.token_usage or {}).get("ai", 0) for r in sub_results)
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
                            "token_usage": {"user": user_bubble_tokens, "ai": total_ai_tokens},
                        })
                        complex_payload["sql_generation_prompt"] = None
                        complex_payload["matched_rules"] = []
                        await emit_done(complex_payload)
                        return
                except Exception as e:
                    print(f"[Complex] 管线异常，降级到常规模式: {e}")
            # ====== 结束复杂问题管线 ======

            # ====== 缓存与 RAG 准备 ======
            await emit_progress("checking_cache", "正在检查缓存与知识库…")
            cached_sql = None

            # 拦截前端传来的强制刷新指令
            if getattr(request, 'force_refresh', False):
                print("🔄 [强制刷新] 接收到重试指令，无视内存精确缓存，触发深度思考！")
                cached_sql = None

                try:
                    training_data = tenant_vn.get_training_data()
                    if training_data is not None and not training_data.empty:
                        sql_docs = training_data[training_data['training_data_type'] == 'sql']
                        for index, row in sql_docs.iterrows():
                            if actual_search_query in row['question']:
                                tenant_vn.remove_training_data(id=row['id'])
                        print(f"🧹 [强制刷新清创] 已清空该问题 '{actual_search_query}' 对应的历史向量。")
                except Exception as e:
                    pass
            else:
                cached_sql = get_cached_exact_sql(question_cache_key)
                if cached_sql:
                    print("[缓存命中] 完全相同问题命中 SQL 缓存，跳过大模型生成")

            # 二级命中：RAG 相似问题召回，提供 Few-Shot 参考
            similar_sql_hint = ""
            if not cached_sql:
                is_force_refresh = getattr(request, 'force_refresh', False)
                similar_items = None if is_force_refresh else get_cached_rag_similar(question_cache_key)

                if similar_items is None:
                    try:
                        similar_items = tenant_vn.get_similar_question_sql(actual_search_query) or []
                    except Exception:
                        similar_items = []
                    set_cached_rag_similar(question_cache_key, similar_items)

                if similar_items:
                    top_item = next(
                        (item for item in similar_items
                         if normalize_question_text(item.get("question", "")) == normalize_question_text(request.query) and item.get("sql")),
                        similar_items[0]
                    )
                    q_demo = (top_item.get("question") or "").strip()
                    sql_demo = strip_sql_fence(top_item.get("sql") or "")

                    if q_demo and sql_demo:
                        similar_sql_hint = (
                            "\n\n【RAG 标准经验库参考（非常重要）】\n"
                            f"知识库中匹配到高度类似的问题: {q_demo}\n"
                            f"对应的标准 SQL 模板:\n{sql_demo}\n"
                            "⚠️ 必须严格遵守：\n"
                            "1. 如果这条参考 SQL 与用户问题相关，请优先复用这条参考 SQL 的表关联逻辑、聚合结构和方言函数。\n"
                            "2. 标准 SQL 模板中可能包含 '?' 作为参数占位符，请你【务必】根据当前用户的实际提问，将所有的 '?' 替换为真实的数值或过滤条件，输出一条可直接在数据库中跑通的成品 SQL！"
                        )

            # ====== 调用共享 SQL 生成管线 ======
            await emit_progress("generating_sql", "正在生成并审查 SQL…")
            pipeline_result = run_sql_generation_pipeline(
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
            )

            sql_generation_prompt = final_query + similar_sql_hint

            # 处理 CLARIFY / CHAT 伪 SQL
            if pipeline_result["is_pseudo_sql"]:
                await emit_done(add_total_elapsed({
                    "message": pipeline_result["pseudo_message"],
                    "sql": None,
                    "data": [],
                    "error": pipeline_result["error"],
                    "chart_suggestion": None,
                    "suggestions": [],
                    "thought_process": pipeline_result["thought_process"],
                    "token_usage": {"user": user_bubble_tokens, "ai": 0},
                })); return

            # 处理执行错误
            if pipeline_result["error"]:
                fail_msg = pipeline_result["error"]
                ai_bubble_tokens = get_token_count(fail_msg, target_llm["model"])
                await emit_done(add_total_elapsed({
                    "title": "SQL任务执行失败",
                    "message": f"系统已按任务链自动重试 3 轮（生成->语法审查->执行），仍未成功。最后原因：{fail_msg}",
                    "sql": pipeline_result["sql"],
                    "data": [],
                    "error": fail_msg,
                    "chart_suggestion": "text_only",
                    "suggestions": [],
                    "thought_process": pipeline_result["thought_process"],
                    "token_usage": {"user": user_bubble_tokens, "ai": ai_bubble_tokens},
                })); return

            json_data = pipeline_result["data"]
            safe_sql = pipeline_result["sql"]
            thought_process = pipeline_result["thought_process"]
            chart_suggestion = pipeline_result["chart_suggestion"]

            # 缓存命中的思考文案兜底
            if cached_sql and not thought_process:
                thought_process = "系统已完美理解您的意图，并直接从极速缓存中提取了经过验证的标准逻辑，无需重新推理。"

            # 缓存成功执行的 SQL
            set_cached_exact_sql(question_cache_key, safe_sql, source="pipeline")
        
        finally:
            tenant_vn.get_related_documentation = original_get_docs

        # 数据已由共享管线处理为 JSON 格式（含 NaN 清洗），直接使用
        message = f"为您找到 {len(json_data)} 条数据分析结果："
        suggestions = []
        title = "数据洞察"
        chart_suggestion = 'table' 
        actual_model = target_llm["model"]
        real_prompt_tokens = 0

        try:
            sample_keys = list(json_data[0].keys()) if json_data else []
            has_numeric = False
            if json_data:
                for k, v in json_data[0].items():
                    if isinstance(v, (int, float)) or (isinstance(v, str) and v.replace('.', '', 1).isdigit()):
                        has_numeric = True
                        break
            
            current_limit = tenant_settings.get("max_limit", 500)
            is_truncated = len(json_data) >= current_limit
            
            count_info = f"共 {len(json_data)} 条"
            if is_truncated:
                count_info += f"（⚠️警报：由于全局安全阈值，底层数据已被强制截断为 {current_limit} 条。这并非真实的数据库全量！）"

            await emit_progress("formatting", "正在总结数据…")

            llm_prompt = f"""
            用户问题：{request.query} 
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
            
            response = new_client.chat.completions.create(
                model=target_llm["model"], 
                messages=[{"role": "user", "content": llm_prompt}], 
                temperature=tenant_settings.get("temperature", 0.1)
            )

            real_prompt_tokens = response.usage.prompt_tokens
            ai_bubble_tokens = response.usage.completion_tokens # 获取 AI 总结气泡的 token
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

        # 新增：在返回给前端之前，提取涉及的表名，并异步写入增量日志
        try:
            # 提取本轮生成的 SQL 中到底用到了哪些底表（复用你已经写好的函数）
            used_tables = list(extract_sql_table_names(safe_sql)) if safe_sql else []
            final_elapsed = round(time.time() - request_start_time, 4)
            # 写入日志文件
            log_qa_record(
                tenant_id=tenant_id, 
                username=username, 
                query=request.query, 
                answer=message, 
                sql=safe_sql, 
                tables=used_tables, 
                elapsed_time=final_elapsed,
                model=actual_model
            )
        except Exception as log_err:
            print(f"日志记录流程异常: {log_err}")


        await emit_done(add_total_elapsed({
            "title": title,
            "message": message,
            "sql": safe_sql,
            "data": json_data,
            "chart_suggestion": chart_suggestion,
            "suggestions": suggestions,
            "actual_model": actual_model,
            "real_usage": real_prompt_tokens,
            "thought_process": thought_process,
            "token_usage": {"user": user_bubble_tokens, "ai": ai_bubble_tokens}
        })); return

    async def _run():
        try:
            await _run_impl()
        except Exception as e:
            await emit_error(f"查询失败: {str(e)}")

    asyncio.create_task(_run())

    async def _stream():
        while True:
            event = await queue.get()
            yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
            if event["type"] in ("done", "error"):
                break

    return StreamingResponse(_stream(), media_type="text/event-stream")

@router.post("/api/run_sql")
def run_sql_direct(request: RunSQLRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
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
        # 🛡️ 终极防线：直接运行 SQL 的物理拦截网关
        # =====================================================================
        if normalized_customer_id:
            # 1. 检查 SQL 中是否已经安全包含了隔离条件
            # if hasattr(tenant_vn, 'validate_isolation'):
            #     is_safe = tenant_vn.validate_isolation(clean_sql)
            # else:
            is_safe = str(normalized_customer_id) in clean_sql
                
            # 2. 如果不安全，启动 AST 自动修复
            if not is_safe:
                print(f"[兜底修复] 发现 AI 漏写隔离条件，正在尝试使用 AST 自动补齐...")
                current_dialect = getattr(tenant_vn, "dialect", "mysql")
                fixed_sql = auto_inject_tenant_isolation(clean_sql, str(normalized_customer_id), current_dialect)
                
                # 验证修复结果是否有效且安全
                if fixed_sql and str(normalized_customer_id) in fixed_sql:
                    print(f"[修复成功] 原始SQL: {clean_sql}")
                    print(f"[修复成功] 修正SQL: {fixed_sql}")
                    clean_sql = fixed_sql  # 用修复后的安全 SQL 替换掉危险 SQL
                else:
                    # 3. 如果 AST 修复依然失败，执行绝对物理掐断
                    print(f"[🚨 严重安全警报] 越权查询拦截！AI 漏写了隔离条件，且 AST 自动修复失败。")
                    print(f"期望条件包含: CustomerId = '{normalized_customer_id}'")
                    print(f"生成的 SQL: {clean_sql}")
                    return {
                        "title": "🔒 数据安全拦截", 
                        "message": f"系统检测到本次查询未包含必要的数据隔离条件（CustomerId = '{normalized_customer_id}'），且自动修复失败。为保护数据安全，后端已物理拦截本次查询！\n\n**建议：**\n系统为了防止跨企业数据泄露，严格要求查询主表时必须包含租户识别码。请尝试重新提问。",
                        "sql": clean_sql, 
                        "data": [], 
                        "error": "🔒 触发最高级别数据安全拦截：AI 漏写隔离条件且无法修复",
                        "chart_suggestion": "text_only", 
                        "suggestions": []
                    }
        
        df = tenant_vn.run_sql(request.sql)
        df = df.replace({float('nan'): None})
        json_data = df.to_dict(orient='records')
        chart_suggestion = 'text_only' if len(df) == 1 and len(df.columns) == 1 else 'bar'
        return {"data": json_data, "chart_suggestion": chart_suggestion}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SQL 执行报错: {str(e)}")

@router.post("/api/analyze")
def analyze_data(req: AnalyzeRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    
    # 从数据库中读取
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    tenant_settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
    
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    
    target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
        
    try:
        if req.sub_results:
            sub_tasks_text = ""
            for sr in req.sub_results:
                if isinstance(sr, dict):
                    sub_tasks_text += f"子任务 {sr.get('id', '?')}: {sr.get('title', '')}\n"
                    sub_tasks_text += f"  查询: {sr.get('query', '')}\n"
                    sub_tasks_text += f"  SQL: {sr.get('sql', '')}\n"
                    data = sr.get('data', [])
                else:
                    sub_tasks_text += f"子任务 {sr.id}: {sr.title}\n"
                    sub_tasks_text += f"  查询: {sr.query}\n"
                    sub_tasks_text += f"  SQL: {sr.sql}\n"
                    data = sr.data or []
                sub_tasks_text += f"  数据: {len(data)} 条结果\n"
                if data:
                    sub_tasks_text += f"  样例: {json.dumps(data[:2], ensure_ascii=False, default=str)}\n"
                sub_tasks_text += "\n"

            prompt = f"""你是一位资深的业务数据分析专家，请对以下【多维度查询结果】进行深度业务分析。

用户原始提问：
{req.query}

各子查询明细：
{sub_tasks_text}

请输出一份专业的数据分析报告，包含：
1. **核心结论**：综合所有维度的数据，用一句话概括最重要的发现
2. **详细分析**：逐项解读每个维度的数据含义、变化趋势和业务含义，用自然的业务语言
3. **业务建议**：基于数据给出可操作的业务建议

要求：使用 Markdown 格式，不要提SQL或技术细节，专注于业务洞察。"""
        else:
            prompt = f"""你是一个资深的数据商业分析师。\n提问："{req.query}"\n数据：{json.dumps(req.data, ensure_ascii=False)}\n请写一段专业、深度的业务洞察报告。"""

        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        analyze_temp = tenant_settings.get("temperature_analyze", 0.2)
        user_bubble_tokens = get_token_count(req.query, target_llm["model"])
        
        response = local_client.chat.completions.create(
            model=target_llm["model"], 
            messages=[{"role": "user", "content": prompt}], 
            temperature=analyze_temp)
        
        ai_bubble_tokens = response.usage.completion_tokens
        return {
            "insight": response.choices[0].message.content,
            "token_usage": {"user": user_bubble_tokens, "ai": ai_bubble_tokens} # [新增]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"洞察失败: {str(e)}")

@router.post("/api/answer_feedback")
def answer_feedback(req: AnswerFeedbackRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"] 
    
    feedback_type = (req.feedback_type or "").strip().lower()
    if feedback_type not in ["like", "dislike"]:
        raise HTTPException(status_code=400, detail="feedback_type 仅支持 like 或 dislike")

    # 1. 更新 SQLite 审计日志 (天然支持增量 Update，不受手抖影响)
    update_qa_feedback_log(tenant_id, username, req.query, feedback_type)

    # 2. 更新 JSON 文件记录 (去重逻辑，防止手抖导致日志膨胀)
    record = {
        "username": username,
        "query": req.query,
        "answer": req.answer,
        "sql": req.sql,
        "feedback_type": feedback_type,
        "timestamp": int(time.time()),
        "tenant_id": tenant_id
    }

    with feedback_lock:
        records = load_feedback_records()
        # 清除该用户对【同一问题】的历史反馈，保证 JSON 里的最终态是干净的
        records = [r for r in records if not (r.get("username") == username and r.get("query") == req.query)]
        records.append(record)
        if len(records) > 3000:
            records = records[-3000:]
        save_feedback_records(records)

    tenant_vn = app_state.get_vn(tenant_id)
    normalized_q = normalize_question_text(req.query)

    if feedback_type in ["like", "up"] and req.sql and req.query:
        # ==========================================
        # 处理点赞：防重复注入 + 覆盖旧错 + 恢复 L1 缓存
        # ==========================================
        try:
            training_data = tenant_vn.get_training_data()
            exists = False
            if training_data is not None and not training_data.empty:
                if 'training_data_type' in training_data.columns:
                    sql_docs = training_data[training_data['training_data_type'] == 'sql']
                    for index, row in sql_docs.iterrows():
                        # 使用完全相等匹配，防止误伤
                        if req.query.strip() == str(row['question']).strip():
                            if req.sql.strip() == str(row['content']).strip():
                                exists = True  # 已经存在完全一致的经验，跳过，防止 ChromaDB 产生冗余
                            else:
                                # 如果存在相同问题但 SQL 不同，说明用户之前赞过错的，现在要覆盖，先删旧
                                tenant_vn.remove_training_data(id=row['id'])
            
            if not exists:
                tenant_vn.train(question=req.query, sql=req.sql)
                print(f"🌟 [知识库] 点赞成功，已将该经验固化到向量库。")
                
            # 【核心修复】：恢复 L1 缓存 (应对用户 先踩 后赞 的手抖情况)
            active_db_name = app_state.active_db_names.get(tenant_id, "")
            tenant_record = db.query(Tenant).filter(Tenant.id == tenant_id).first()
            settings = tenant_record.settings if tenant_record and tenant_record.settings else get_default_tenant_settings()
            default_llm_id = settings.get("default_llm_id", "")
            
            # 重建 Key，强行把刚刚点赞的正确 SQL 塞回一级缓存中！
            cache_key = build_question_cache_key(tenant_id, active_db_name, default_llm_id, req.query)
            set_cached_exact_sql(cache_key, req.sql, source="feedback_restore")
            
        except Exception as e:
            print(f"点赞自动学习写入 SQL 经验库失败: {e}")
            
    elif feedback_type in ["dislike", "down"] and req.query:
        # 1. 清理内存缓存 (这里依然保留清理逻辑。因为大模型既然生成错了，清空 L1 缓存可以强迫它下一次重新去库里认真检索一次，打破错误的惯性)
        normalized_q = normalize_question_text(req.query)
        with cache_lock:
            exact_keys_to_delete = [k for k in exact_sql_cache.keys() if normalized_q in k]
            for k in exact_keys_to_delete:
                exact_sql_cache.pop(k, None)
                
            rag_keys_to_delete = [k for k in rag_similar_cache.keys() if normalized_q in k]
            for k in rag_keys_to_delete:
                rag_similar_cache.pop(k, None)
                
        # 2. 精准清理 ChromaDB (修复：增加 SQL 内容的双重比对，保护正确经验不被幻觉连累)
        try:
            training_data = tenant_vn.get_training_data()
            deleted_count = 0
            if training_data is not None and not training_data.empty:
                if 'training_data_type' in training_data.columns:
                    sql_docs = training_data[training_data['training_data_type'] == 'sql']
                    for index, row in sql_docs.iterrows():
                        # 【双重锁】：问题相同 且 被踩的SQL和库里存的SQL一模一样，才执行删除！
                        if req.query.strip() == str(row['question']).strip() and req.sql.strip() == str(row['content']).strip():
                            tenant_vn.remove_training_data(id=row['id'])
                            deleted_count += 1
                            
            if deleted_count > 0:
                print(f"🧹 [清理缓存] 收到点踩，已从向量库中彻底抹除 {deleted_count} 条错误经验。")
            else:
                print(f"🛡️ [数据保护] 收到点踩，但该错误 SQL 并非来自知识库，系统已完美拦截误杀，保护了底层正确经验！")
        except Exception as e:
            print(f"清理向量库失败: {e}")

    # 动态提示词
    msg = "感谢点赞！系统已记录该正确逻辑。" if feedback_type in ["like", "up"] else "已收到反馈！错误的系统记忆已被即时抹除。"
    return {"status": "success", "message": msg}

@router.get("/api/suggestions")
def get_dynamic_suggestions(llm_id: str = None, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    
    # 从数据库中读取
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    tenant_settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
    
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    
    target_llm = next((llm for llm in saved_llms if llm["id"] == llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

    default_suggestions = [
        {"icon": "📊", "title": "数据概览", "desc": "查询全表总数或核心指标的总和"},
        {"icon": "📈", "title": "趋势分析", "desc": "按时间维度展示核心业务的数据走势"},
        {"icon": "🏆", "title": "排行榜单", "desc": "列出表现最好的 Top 10 数据"},
        {"icon": "⚠️", "title": "异常预警", "desc": "查找低于平均值或状态异常的记录"}
    ]
    try:
        current_db = app_state.active_db_names.get(tenant_id)
        if not current_db:
            return default_suggestions

        safe_db_name = current_db.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
        cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{tenant_id}_{safe_db_name}.json")
        
        if os.path.exists(cache_file):
            with open(cache_file, "r", encoding="utf-8") as f: 
                cached_suggestions = json.load(f)
            if len(cached_suggestions) >= 4: 
                return random.sample(cached_suggestions, 4)
            elif len(cached_suggestions) > 0: 
                return cached_suggestions

        if not saved_llms:
            return default_suggestions

        schema_summary = ""
        try:
            df_schema = app_state.get_vn(tenant_id).run_sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20")
            schema_summary = df_schema.to_string()
        except Exception:
            try:
                df_schema = app_state.get_vn(tenant_id).run_sql("SELECT name FROM sqlite_master WHERE type='table' LIMIT 20")
                schema_summary = df_schema.to_string()
            except Exception:
                schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        prompt = f"""
        你是一个资深数据分析师。当前数据库的表结构如下：\n{schema_summary}\n
        请推测 12 个高质量的业务分析问题，输出严格的 JSON 数组。
        
        【出题红线与原则（极度重要）】：
        1. 防超时熔断：每一个问题【必须】自带明确且合理的时间范围限制（如"近30天"、"今年"、"上个月"、"最近一周"等），绝对禁止询问全量历史数据！
        2. 图表完美渲染：为了能画出漂亮的柱状图或饼图，每个问题【只能询问 1 个核心数值指标】（例如：只能问"参与人数"，或只能问"积分总额"，绝对不能在同一个问题里同时问两者），并且搭配 1 到 2 个分类维度（如：按省份、按渠道、按日期分类）。
        3. 规避语法错误：问题中尽量避免需要复杂同环比的提问（因为低版本数据库不支持窗口函数）。
        4. JSON 格式：包含 icon (1个Emoji), title (10字内短标题), desc (能被直接转化为极简 SQL 的提问文字)。
        """
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = tenant_settings.get("temperature_suggest", 0.8)
        response = local_client.chat.completions.create(
            model=target_llm["model"], 
            messages=[{"role": "user", "content": prompt}], 
            temperature=suggest_temp
        )
        json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
        
        if json_str:
            suggestions = json.loads(json_str.group(0))
            with open(cache_file, "w", encoding="utf-8") as f: 
                json.dump(suggestions, f, ensure_ascii=False, indent=2)
            return random.sample(suggestions, 4) if len(suggestions) >= 4 else suggestions
            
        return default_suggestions
        
    except Exception as e:
        print(f"⚠️ 自动生成推荐问题失败: {e}")
        return default_suggestions
    

@router.post("/api/refresh_suggestions")
def refresh_suggestions(req: RefreshSuggestionsRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    try:
        # 从数据库中读取配置
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        tenant_settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()
        
        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")
        
        target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
            
        # 补充大模型配置为空的物理拦截
        if not target_llm:
            raise HTTPException(status_code=400, detail="系统未配置可用大模型，请联系管理员。")
            
        current_db = app_state.active_db_names.get(tenant_id)
        if not current_db:
            raise HTTPException(status_code=400, detail="未连接任何数据库")

        print(f"🚀 正在强制请求大模型为 {current_db} 重新生成推荐问题...")
        
        schema_summary = ""
        try:
            training_data = app_state.get_vn(tenant_id).get_training_data()
            if training_data is not None and not training_data.empty: # 严谨的判空
                if 'training_data_type' in training_data.columns:
                    ddl_df = training_data[training_data['training_data_type'] == 'ddl']
                    if not ddl_df.empty:
                        schema_summary = "\n".join(ddl_df['content'].tolist())[:4000]
                        print("✅ 探测到管理员已挂载精准资产，将基于已挂载的表生成推荐问题！")
        except Exception as e:
            print(f"⚠️ 读取挂载资产时发出警告 (可忽略): {e}")

        if not schema_summary:
            print("⚠️ 未探测到挂载资产，执行全局底层嗅探...")
            try:
                df_schema = app_state.get_vn(tenant_id).run_sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20")
                schema_summary = df_schema.to_string()
            except Exception:
                try:
                    df_schema = app_state.get_vn(tenant_id).run_sql("SELECT name FROM sqlite_master WHERE type='table' LIMIT 20")
                    schema_summary = df_schema.to_string()
                except Exception:
                    schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        prompt = f"""
        你是一个资深数据分析师。当前数据库的表结构如下：\n{schema_summary}\n
        请推测 12 个高质量的业务分析问题，输出严格的 JSON 数组。
        
        【出题红线与原则（极度重要）】：
        1. 防超时熔断：每一个问题【必须】自带明确且合理的时间范围限制（如"近30天"、"今年"、"上个月"、"最近一周"等），绝对禁止询问全量历史数据！
        2. 图表完美渲染：为了能画出漂亮的柱状图或饼图，每个问题【只能询问 1 个核心数值指标】（例如：只能问"参与人数"，或只能问"积分总额"，绝对不能在同一个问题里同时问两者），并且搭配 1 到 2 个分类维度（如：按省份、按渠道、按日期分类）。
        3. 规避语法错误：问题中尽量避免需要复杂同环比的提问（因为低版本数据库不支持窗口函数）。
        4. JSON 格式：包含 icon (1个Emoji), title (10字内短标题), desc (能被直接转化为极简 SQL 的提问文字)。
        """
        
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = float(tenant_settings.get("temperature_suggest", 0.8))
        
        try:
            response = local_client.chat.completions.create(
                model=target_llm["model"],
                messages=[{"role": "user", "content": prompt}],
                temperature=suggest_temp
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"大模型 API 请求超时或失败，请检查网络和 API Key: {str(e)}")
        
        # JSON 提取器（兼容 DeepSeek-R1 / Qwen 等推理模型）
        content = response.choices[0].message.content
        
        # 1. 物理消灭所有的 <think>...</think> 思考过程
        content = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL)
        
        # 2. 清理 Markdown 标记
        clean_content = content.replace("```json", "").replace("```", "").strip()
        
        # 3. 提取最终的 JSON 数组
        start_idx = clean_content.find('[')
        end_idx = clean_content.rfind(']')
        
        if start_idx == -1 or end_idx == -1:
            print(f"❌ 大模型返回格式错误 (已剔除思考过程):\n{clean_content}")
            raise HTTPException(status_code=500, detail="大模型未返回有效的 JSON 数组，请再试一次")
            
        json_str = clean_content[start_idx:end_idx+1]
        
        try:
            questions_list = json.loads(json_str)
        except json.JSONDecodeError as e:
            print(f"❌ JSON 解析失败的纯净文本:\n{json_str}")
            raise HTTPException(status_code=500, detail=f"大模型生成的 JSON 格式损坏: {str(e)}")
        
        safe_db_name = current_db.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
        cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{tenant_id}_{safe_db_name}.json")
        
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(questions_list, f, ensure_ascii=False, indent=2)
            
        return {"status": "success", "data": random.sample(questions_list, min(4, len(questions_list)))}
        
    except HTTPException as he:
        # 让 400 等主动抛出的错误正常穿透返回给前端
        raise he
    except Exception as e:
        import traceback
        traceback.print_exc()  # 将错误堆栈详细打印到你的控制台，方便后续排查
        raise HTTPException(status_code=500, detail=f"未知错误: {str(e)}")
    

@router.post("/api/extract_rule")
def extract_business_rule(req: ExtractRuleRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"] 
    
    try:
        # 从数据库中读取
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        tenant_settings = tenant.settings if tenant and tenant.settings else get_default_tenant_settings()

        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")
        target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        chat_text = "\n".join([
            f"[{m.get('role', 'unknown')}]: {m.get('content') or m.get('message') or ''}"
            for m in req.history[-8:]
        ])

        prompt = f"""
        你是一个严谨的数据资产管理员。请阅读以下用户与AI的最近对话记录：
        {chat_text}
        
        【提取任务与原则，请严格遵守】：
        1. 跨轮次指代解析：如果对话中 AI 提问了"什么是 X"，用户在下一轮回答"是指 Y"或纯粹的解释，你必须结合上下文，完整提取出"X 的定义是 Y"。绝不能忽略跨气泡的解释！
        2. 独立分离：如果对话中出现了多个不相关的概念（例如分别解释了"高销月"和"低销月"），【必须】将它们拆分为独立的规则实体，绝不能合并成一句话！
        3. 忽略闲聊：只提取明确的业务规则、指标口径或术语定义。
        4. 实体强绑定 (Entity Binding)：如果用户定义的术语是一个通用形容词（如"高销量"、"优质"、"活跃"、"大客户"），你【必须】结合上下文，找出这个形容词修饰的【具体业务对象（实体）】。例如：绝不能只提取"高销量的定义是大于200"，必须提取为"【流派】的高销量定义是大于200"。规则的 `rule_name` 必须包含该实体名（如"流派高销量定义"）。

        【输出格式】：
        你必须且只能输出一个合法的 JSON 数组，每个对象代表一条独立的规则，包含 `rule_name` 和 `rule_content` 两个字段。
        例如：
        [
            {{"rule_name": "高销月定义", "rule_content": "平均销量超过6的月份"}},
            {{"rule_name": "低销月定义", "rule_content": "平均销量小于等于3的月份"}}
        ]
        如果没有找到明确的定义，或者信息太模糊，请严格输出空数组：[]。
        不要包含任何 markdown 代码块标记 (如 ```json)，不要输出其他废话。
        """

        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1 
        )

        result_text = response.choices[0].message.content.strip()
        ai_tokens = response.usage.completion_tokens if hasattr(response, 'usage') and response.usage else get_token_count(result_text)
        user_tokens = get_token_count(prompt)
        json_match = re.search(r'\[.*\]', result_text, re.DOTALL)
        if not json_match:
            raise HTTPException(status_code=400, detail="未在当前上下文中探测到明确的业务术语定义，或 AI 输出格式异常。")

        rules_list = json.loads(json_match.group())
        
        if not rules_list:
            raise HTTPException(status_code=400, detail="未在当前上下文中探测到明确的业务术语定义，或对话已超出记忆范围。")
            
        added_rules = []
        for rule in rules_list:
            rule_name = rule.get("rule_name", "业务规则")
            rule_content = rule.get("rule_content", "")
            
            prefix = f"[USER:{username}]" if req.scope == "personal" else "[GLOBAL]"
            rule_text = f"{prefix} {rule_name}: {rule_content}"

            app_state.get_vn(tenant_id).train(documentation=rule_text)
            added_rules.append(rule_text)

        return {
            "status": "success",
            "message": "提炼成功",
            "rules": added_rules
        }

    except HTTPException as he:
        raise he
    except json.JSONDecodeError:
        raise HTTPException(status_code=500, detail="AI 生成的规则格式解析失败，请重试。")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"提炼失败: {str(e)}")