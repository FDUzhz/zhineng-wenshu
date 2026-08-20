"""RAG retrieval and prompt helpers for Text2SQL."""

import re

import sqlglot
from sqlglot import exp

from services.ddl_utils import normalize_legacy_ddl_comments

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


def _normalized_query_coverage(query: str, text: str) -> float:
    """Return bounded lexical coverage without rewarding repeated weak hits."""
    terms = _build_query_match_terms(query)
    if not terms or not text:
        return 0.0
    normalized_text = text.lower()
    total_weight = sum(len(term) for term in terms)
    matched_weight = sum(len(term) for term in terms if term in normalized_text)
    return round(matched_weight / max(total_weight, 1), 3)


def estimate_ddl_retrieval_quality(
    query: str,
    selected_ddl: str,
    vector_ddl: str = "",
    supplemental_table_names: set[str] | None = None,
    supplemental_evidence_quality: float = 1.0,
) -> float:
    """Estimate DDL relevance from independent retrieval evidence."""
    selected_tables = extract_table_names_from_ddl(selected_ddl)
    if not selected_tables:
        return 0.0

    lexical = _normalized_query_coverage(query, selected_ddl)
    # ``selected_ddl`` is assembled from ``vector_ddl`` below.  Measuring their
    # overlap would therefore be circular evidence: an unrelated vector result
    # would always make itself look reliable.  Only use how well the raw vector
    # result addresses the query as a weak, single-source signal.
    vector_lexical = _normalized_query_coverage(query, _coerce_text(vector_ddl))
    supplemental = {name.lower() for name in supplemental_table_names or set() if name}
    supplemental_coverage = (
        len(selected_tables & supplemental)
        / max(len(supplemental), 1)
        * min(max(supplemental_evidence_quality, 0.0), 1.0)
    )

    # Source agreement is stronger evidence than the number of returned tables.
    # A vector hit alone is deliberately capped below the confidence at which
    # callers should treat a table as well-supported.
    vector_quality = 0.25 + vector_lexical * 0.7 if vector_lexical > 0 else 0.0
    quality = max(lexical * 0.7, vector_quality, supplemental_coverage * 0.8)
    agreeing_sources = sum(value > 0 for value in (lexical, supplemental_coverage))
    if agreeing_sources >= 2:
        quality += 0.15
    return round(min(quality, 1.0), 3)


def estimate_rule_retrieval_quality(query: str, rule_docs: list[str], vector_docs: list[str]) -> float:
    """Score the displayed rules by relevance, never by raw rule count."""
    if not rule_docs:
        return 0.0
    coverages = [_normalized_query_coverage(query, doc) for doc in rule_docs]
    lexical = max(coverages, default=0.0)
    vector_set = set(vector_docs or [])
    vector_ratio = sum(doc in vector_set for doc in rule_docs) / len(rule_docs)
    quality = max(lexical * 0.8, vector_ratio * 0.45)
    if lexical > 0 and vector_ratio > 0:
        quality += 0.15
    return round(min(quality, 1.0), 3)


def estimate_similar_sql_quality(query: str, similar_items: list) -> float:
    """Score SQL examples by how closely their questions match the query."""
    if not similar_items:
        return 0.0
    normalized_query = normalize_question_text(query)
    best = 0.0
    for item in similar_items:
        question = (item.get("question") or "").strip()
        if not question:
            continue
        if normalize_question_text(question) == normalized_query:
            return 1.0
        best = max(best, _normalized_query_coverage(query, question))
    return round(best, 3)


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


def filter_sql_items_by_relevance(query: str, items: list[dict], max_items: int = 6) -> list[dict]:
    """Filter standard SQL examples by keyword relevance for user-facing search."""
    if not items:
        return []

    terms = _build_query_match_terms(query)
    if not terms:
        return items[:max_items]

    scored = []
    for item in items:
        question = (item.get("question") or "").strip()
        sql = strip_sql_fence(item.get("sql") or "")
        if not question and not sql:
            continue

        score = _keyword_score_doc(terms, question) * 2 + _keyword_score_doc(terms, sql)
        if normalize_question_text(question) == normalize_question_text(query):
            score += 20
        scored.append((score, item))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for score, item in scored if score >= 3][:max_items]


def build_sql_search_corpus(training_rows: list[dict]) -> list[dict]:
    """Build standard SQL search items from Vanna training data rows."""
    corpus = []
    for row in training_rows or []:
        if row.get("training_data_type") != "sql":
            continue
        question = (row.get("question") or "").strip()
        sql = (row.get("sql") or row.get("content") or "").strip()
        if not question and not sql:
            continue
        corpus.append({
            "id": str(row.get("id", "")),
            "question": question,
            "sql": sql,
        })
    return corpus


def merge_sql_search_items(*item_lists: list[dict]) -> list[dict]:
    """Merge vector and keyword SQL candidates, de-duplicating by question + SQL."""
    merged = []
    seen = set()
    for items in item_lists:
        for item in items or []:
            question = (item.get("question") or "").strip()
            sql = (item.get("sql") or item.get("content") or "").strip()
            if not question and not sql:
                continue
            key = (normalize_question_text(question), strip_sql_fence(sql))
            if key in seen:
                continue
            seen.add(key)
            normalized = dict(item)
            normalized["question"] = question
            normalized["sql"] = sql
            merged.append(normalized)
    return merged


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

        return [
            normalize_legacy_ddl_comments(str(x).strip())
            for x in td['content'].tolist()
            if str(x).strip()
        ]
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


def _split_ddl_statements(ddl_text: str) -> list[str]:
    """Split a retrieval payload into individual CREATE TABLE statements."""
    text = normalize_legacy_ddl_comments(_coerce_text(ddl_text)).strip()
    if not text:
        return []
    chunks = re.split(r"(?=^\s*CREATE\s+TABLE\b)", text, flags=re.IGNORECASE | re.MULTILINE)
    return [chunk.strip() for chunk in chunks if extract_table_names_from_ddl(chunk)]


def rank_ddl_candidates(
    query: str,
    vector_ddl: str,
    ddl_corpus: list[str],
    supplemental_table_names: set[str] | None = None,
) -> list[dict]:
    """Fuse DDL candidates by table and rank them using independent evidence.

    Vanna's DDL API intentionally returns semantic *candidates*, not verified
    table choices.  Ranking at table granularity prevents a long, noisy vector
    result from consuming the whole prompt before rule- or SQL-derived tables
    can be considered.
    """
    terms = _build_query_match_terms(query)
    supplemental = {str(name).lower() for name in supplemental_table_names or set() if name}
    by_key: dict[tuple[str, ...], dict] = {}

    def add(ddl_text: str, source: str, rank: int):
        for statement in _split_ddl_statements(ddl_text):
            table_names = extract_table_names_from_ddl(statement)
            key = tuple(sorted(table_names))
            if not key:
                continue
            item = by_key.setdefault(key, {
                "ddl": statement,
                "tables": table_names,
                "sources": set(),
                "vector_rank": None,
            })
            item["sources"].add(source)
            if source == "vector":
                prior = item["vector_rank"]
                item["vector_rank"] = rank if prior is None else min(prior, rank)

    for index, ddl in enumerate(_split_ddl_statements(vector_ddl)):
        add(ddl, "vector", index)
    for ddl in ddl_corpus or []:
        add(ddl, "corpus", 0)

    ranked = []
    for item in by_key.values():
        text = item["ddl"]
        lexical_score = _keyword_score_doc(terms, text)
        table_score = 0
        for table_name in item["tables"]:
            for token in table_name.split("_"):
                if token and token in terms:
                    table_score += len(token) * 2
        supplemental_hit = bool(item["tables"] & supplemental)
        # The vector rank is a tie-breaker rather than the dominant signal.
        # Rule/SQL-derived supplemental tables remain first-class evidence.
        vector_bonus = (
            max(0, 3 - (item["vector_rank"] or 0))
            if "vector" in item["sources"] else 0
        )
        source_bonus = 8 if supplemental_hit else 0
        score = lexical_score + table_score + vector_bonus + source_bonus
        ranked.append({
            **item,
            "score": score,
            "lexical_score": lexical_score + table_score,
            "supplemental": supplemental_hit,
        })

    ranked = [
        item for item in ranked
        if item["lexical_score"] > 0 or item["supplemental"] or "vector" in item["sources"]
    ]
    ranked.sort(
        key=lambda item: (
            -item["score"],
            -item["lexical_score"],
            -int(item["supplemental"]),
            item["vector_rank"] if item["vector_rank"] is not None else 10**6,
            sorted(item["tables"]),
        )
    )
    return ranked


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
    ranked = rank_ddl_candidates(
        query=query,
        vector_ddl=vector_ddl,
        ddl_corpus=ddl_corpus,
        supplemental_table_names=supplemental_table_names,
    )
    return "\n\n".join(item["ddl"] for item in ranked[:max_items]).strip()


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
    """Build a prompt section while keeping extracted knowledge non-authoritative."""
    if not rule_docs:
        return ""
    top_prompt_rules = rule_docs[:max_items]
    confirmed_knowledge = [doc for doc in top_prompt_rules if "【已确认业务知识】" in doc]
    authoritative_rules = [doc for doc in top_prompt_rules if doc not in confirmed_knowledge]
    sections = []
    if authoritative_rules:
        rules_text = "\n".join([f"{i+1}. {d}" for i, d in enumerate(authoritative_rules)])
        sections.append(
            f"【命中业务规则（Top {len(authoritative_rules)}，按相关性重排，必须优先遵守）】\n"
            f"{rules_text}"
        )
    if confirmed_knowledge:
        knowledge_text = "\n".join([f"{i+1}. {d}" for i, d in enumerate(confirmed_knowledge)])
        sections.append(
            "【命中已确认业务知识（仅作语义和口径参考）】\n"
            "这些条目不包含本次查询结果或临时条件；仅在与用户当前问题一致时参考，"
            "不得覆盖用户明确的筛选、时间范围或权限约束。\n"
            f"{knowledge_text}"
        )
    return "\n" + "\n\n".join(sections) + "\n"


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
    """Aggregate evidence quality without treating result counts as relevance."""
    quality = retrieved.retrieval_quality or {}
    ddl_quality = float(quality.get("ddl", 0.0))
    rule_quality = float(quality.get("rules", 0.0))
    similar_quality = float(quality.get("similar_sql", 0.0))

    if not retrieved.ddl:
        return 0.0

    # Rules and SQL examples are optional for many valid questions, so absence is
    # neutral rather than a failure. Present but weak evidence lowers the score.
    effective_rule_quality = rule_quality if retrieved.rule_docs else 0.5
    effective_similar_quality = similar_quality if retrieved.similar_items else 0.5
    score = 0.65 * ddl_quality + 0.2 * effective_rule_quality + 0.15 * effective_similar_quality
    return round(min(max(score, 0.0), 1.0), 2)
