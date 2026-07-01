"""RAG retrieval and prompt helpers for Text2SQL."""

import re

import sqlglot
from sqlglot import exp

from services.query_context import RetrievedContext


def _coerce_text(value) -> str:
    """Coerce Vanna retrieval outputs (str/list/tuple/etc.) into prompt-safe text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return "\n\n".join(_coerce_text(item) for item in value if _coerce_text(item).strip())
    return str(value)


def normalize_question_text(text: str) -> str:
    """Normalize question text for exact matching."""
    return " ".join((text or "").strip().lower().split())


def strip_sql_fence(raw_sql: str) -> str:
    """Remove markdown SQL fences from a SQL snippet."""
    if not raw_sql:
        return ""
    raw_sql = _coerce_text(raw_sql)
    return re.sub(r'```sql\\n?|```', '', raw_sql, flags=re.IGNORECASE).strip()


def extract_sql_table_names(sql: str) -> set[str]:
    """Extract table names from a SQL query."""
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

    for m in re.finditer(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)", sql, flags=re.IGNORECASE):
        table_name = (m.group(1) or "").strip()
        if table_name:
            names.add(table_name.lower())
    return names


def _build_query_match_terms(query: str) -> set[str]:
    """Build mixed Chinese/English keyword terms for retrieval scoring."""
    text = (query or "").strip().lower()
    if not text:
        return set()

    stop_terms = {
        "请", "帮我", "帮忙", "查询", "统计", "分析", "当前", "现在", "一下", "一下子",
        "数据", "情况", "是什么", "多少", "请问", "给我", "看看",
    }

    terms = set()
    for token in re.findall(r"[a-z0-9_]{2,}", text):
        terms.add(token)

    for chunk in re.findall(r"[一-鿿]{2,}", text):
        if chunk not in stop_terms:
            terms.add(chunk)

        max_n = min(4, len(chunk))
        for n in range(2, max_n + 1):
            for i in range(0, len(chunk) - n + 1):
                sub = chunk[i:i + n]
                if sub not in stop_terms:
                    terms.add(sub)

    return terms


def _keyword_score_doc(terms: set[str], doc: str) -> int:
    """Score a document by keyword hit count and term length."""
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


def filter_rule_docs_by_relevance(query: str, docs: list[str], max_items: int = 6) -> list[str]:
    """Filter business rule docs by keyword relevance."""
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

        score = _keyword_score_doc(terms, raw_doc)
        if "全局架构" in raw_doc:
            score -= 2
        if "数据表规则" in raw_doc:
            score -= 1
        scored.append((score, raw_doc))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [doc for score, doc in scored if score >= 3][:max_items]


def _filter_rule_docs_by_scope(docs: list[str], username: str, tenant_id: str | None = None) -> list[str]:
    """Filter docs by tenant/user/global scope."""
    valid_docs = []
    username_upper = (username or "").upper()
    tenant_upper = (tenant_id or "").upper()
    for d in docs or []:
        text = (d or "").strip()
        text_upper = text.upper()
        if not text:
            continue
        if tenant_upper and text_upper.startswith(f"[TENANT:{tenant_upper}]"):
            valid_docs.append(text)
        elif username_upper and text_upper.startswith(f"[USER:{username_upper}]"):
            valid_docs.append(text)
        elif text_upper.startswith("[GLOBAL]"):
            valid_docs.append(text)
        elif not text_upper.startswith("[USER:") and not text_upper.startswith("[TENANT:"):
            valid_docs.append(text)
    return valid_docs


def _load_keyword_docs_from_training_data(tenant_vn, username: str, tenant_id: str | None = None) -> list[str]:
    """Load documentation entries from Vanna training data."""
    try:
        td = tenant_vn.get_training_data()
        if td is None or td.empty:
            return []

        if 'training_data_type' in td.columns:
            td = td[td['training_data_type'] == 'documentation']
        if td is None or td.empty or 'content' not in td.columns:
            return []

        raw_docs = [str(x).strip() for x in td['content'].tolist() if str(x).strip()]
        return _filter_rule_docs_by_scope(raw_docs, username, tenant_id)
    except Exception:
        return []


def _load_ddl_docs_from_training_data(tenant_vn) -> list[str]:
    """Load DDL entries from Vanna training data."""
    try:
        td = tenant_vn.get_training_data()
        if td is None or td.empty:
            return []

        if 'training_data_type' in td.columns:
            td = td[td['training_data_type'] == 'ddl']
        if td is None or td.empty or 'content' not in td.columns:
            return []

        return [str(x).strip() for x in td['content'].tolist() if str(x).strip()]
    except Exception:
        return []


def extract_table_names_from_ddl(ddl_text: str) -> set[str]:
    """Extract CREATE TABLE names from DDL text."""
    ddl_text = _coerce_text(ddl_text)
    if not ddl_text:
        return set()
    names = set()
    for match in re.finditer(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?"
        r"[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?",
        ddl_text,
        flags=re.IGNORECASE,
    ):
        names.add(match.group(1).lower())
    return names


def hybrid_retrieve_ddl(
    query: str,
    vector_ddl: str,
    ddl_corpus: list[str],
    max_items: int = 8,
    supplemental_table_names: set[str] | None = None,
) -> str:
    """Merge Vanna vector DDL retrieval with keyword DDL fallback retrieval.

    supplemental_table_names: table names extracted from matched rule docs that
    should be added even if vector similarity or keyword scoring missed them.
    This closes the semantic gap where a table's DDL contains no business-domain
    keywords (e.g. "活跃" never appears in afe_scanqrcode_record's DDL).
    """
    merged = []
    seen_tables = set()
    vector_ddl = _coerce_text(vector_ddl)

    def add_ddl(ddl: str):
        raw = (ddl or "").strip()
        if not raw:
            return
        table_names = extract_table_names_from_ddl(raw)
        dedupe_key = tuple(sorted(table_names)) or (raw[:120],)
        if dedupe_key in seen_tables:
            return
        seen_tables.add(dedupe_key)
        merged.append(raw)

    # 1. Supplemental tables from matched rule docs (inserted first so they are
    #    never crowded out by the max_items cap).  Vector retrieval may return
    #    more than max_items candidates, so we reserve slots for these before
    #    any other tables are added.
    if supplemental_table_names:
        normalized = {t.lower() for t in supplemental_table_names if t}
        for ddl in ddl_corpus or []:
            ddl_text = _coerce_text(ddl)
            if extract_table_names_from_ddl(ddl_text) & normalized:
                add_ddl(ddl_text)

    # 2. Vector-retrieved DDL
    for chunk in re.split(r"\n(?=CREATE\s+TABLE\b)", vector_ddl or "", flags=re.IGNORECASE):
        add_ddl(chunk)

    # 3. Keyword-scored DDL from full corpus
    terms = _build_query_match_terms(query)
    scored = []
    for ddl in ddl_corpus or []:
        ddl = _coerce_text(ddl)
        score = _keyword_score_doc(terms, ddl)
        for table_name in extract_table_names_from_ddl(ddl):
            for token in table_name.split("_"):
                if token and token in terms:
                    score += len(token) * 2
        if score > 0:
            scored.append((score, ddl))

    scored.sort(key=lambda x: x[0], reverse=True)
    for _, ddl in scored[:max_items]:
        add_ddl(ddl)

    return "\n\n".join(merged[:max_items]).strip()


def hybrid_retrieve_rule_docs(
    query: str,
    vector_docs: list[str],
    keyword_corpus_docs: list[str],
    max_items: int = 8,
) -> list[str]:
    """Merge vector-retrieved and keyword-retrieved business rule docs."""
    terms = _build_query_match_terms(query)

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
        if doc.startswith("[USER:") or doc.startswith("[TENANT:"):
            score += 2
        if "全局架构" in doc:
            score -= 2
        if "数据表规则" in doc:
            score -= 1
        reranked.append((score, doc))

    reranked.sort(key=lambda x: x[0], reverse=True)
    return [doc for score, doc in reranked if score >= 3][:max_items]


def build_matched_rules_prompt(rule_docs: list[str], max_items: int = 3) -> str:
    """Build a prompt section from matched rule docs."""
    if not rule_docs:
        return ""
    top_prompt_rules = rule_docs[:max_items]
    rules_text = "\n".join([f"{i+1}. {d}" for i, d in enumerate(top_prompt_rules)])
    return (
        f"\n【命中业务规则（Top {len(top_prompt_rules)}，按相关性重排，必须优先遵守）】\n"
        f"{rules_text}\n"
    )


MYSQL_ONLY_SQL_PATTERNS = [
    r"\bDATE_SUB\s*\(",
    r"\bDATEDIFF\s*\(",
    r"\bGROUP_CONCAT\s*\(",
    r"\bIFNULL\s*\(",
    r"\bCURDATE\s*\(",
    r"\bCAST\s*\(.+?\s+AS\s+(SIGNED|CHAR)\s*\)",
]


def _sql_looks_cross_dialect(sql: str, dialect: str) -> bool:
    if (dialect or "").lower() != "clickhouse":
        return False
    return any(re.search(pattern, sql or "", flags=re.IGNORECASE | re.DOTALL) for pattern in MYSQL_ONLY_SQL_PATTERNS)


def collect_tables_from_sql_examples(similar_items: list, dialect: str) -> set[str]:
    """Extract table names referenced in retrieved SQL examples.

    Called before DDL retrieval so that tables used in matched SQL examples
    are included in the DDL prompt even when vector similarity on the DDL
    collection misses them (semantic gap: business term not in DDL text).
    This breaks the circular dependency where filter_similar_sql_items would
    reject the very SQL examples that could bridge that gap.
    """
    tables: set[str] = set()
    for item in similar_items or []:
        sql = strip_sql_fence(item.get("sql") or "")
        if not sql or _sql_looks_cross_dialect(sql, dialect):
            continue
        tables.update(extract_sql_table_names(sql))
    return tables


def filter_similar_sql_items(similar_items: list, current_ddl: str, dialect: str, max_items: int = 3) -> list:
    """Filter stale or cross-dialect SQL examples before few-shot prompting."""
    if not similar_items:
        return []

    available_tables = extract_table_names_from_ddl(current_ddl)
    if not available_tables:
        return []

    filtered = []
    for item in similar_items:
        sql = strip_sql_fence(item.get("sql") or "")
        if not sql:
            continue
        if _sql_looks_cross_dialect(sql, dialect):
            continue
        sql_tables = extract_sql_table_names(sql)
        if available_tables and sql_tables and not sql_tables.issubset(available_tables):
            continue
        filtered.append(item)
        if len(filtered) >= max_items:
            break
    return filtered


def build_similar_sql_hint(
    similar_items: list,
    actual_query: str,
    original_query: str,
    dialect: str = "",
) -> tuple[str, dict | None]:
    """Convert similar question-SQL examples into a few-shot prompt hint."""
    if not similar_items:
        return "", None

    top_item = next(
        (
            item for item in similar_items
            if normalize_question_text(item.get("question", "")) == normalize_question_text(original_query) and item.get("sql")
        ),
        similar_items[0],
    )
    q_demo = (top_item.get("question") or "").strip()
    sql_demo = strip_sql_fence(top_item.get("sql") or "")
    if not q_demo or not sql_demo:
        return "", top_item

    hint = (
        "\n\n【RAG 标准经验库参考】\n"
        f"知识库中匹配到类似问题: {q_demo}\n"
        f"对应 SQL 示例:\n{sql_demo}\n"
        "使用规则：\n"
        "1. 这是一条可参考的 few-shot 示例，不是必须照抄的最终答案。\n"
        "2. 仅当它与当前问题、当前 DDL、当前数据库方言一致时，才复用其表关联逻辑和聚合结构。\n"
        "3. 如果示例 SQL 与当前问题不完全一致，请以当前问题和 DDL 为准，重新生成可执行 SQL。\n"
        "4. 示例 SQL 中如包含 '?' 参数占位符，请根据当前用户问题替换为真实过滤条件。\n"
        f"5. 当前数据库方言是 {dialect or 'unknown'}，示例中的函数必须改写为当前方言可执行写法。\n"
        f"\n当前问题: {actual_query}\n"
    )
    return hint, top_item


def estimate_retrieval_confidence(retrieved: RetrievedContext) -> float:
    """Estimate rough RAG confidence for trace and quality gates."""
    score = 0.0
    if retrieved.ddl:
        score += 0.45
    if retrieved.rule_docs:
        score += min(0.25, 0.05 * len(retrieved.rule_docs))
    if retrieved.similar_items:
        score += 0.2
    if retrieved.forced_table_candidates:
        score += 0.1
    return round(min(score, 1.0), 2)
