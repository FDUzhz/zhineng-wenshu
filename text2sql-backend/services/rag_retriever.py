"""RAG retrieval and prompt helpers for Text2SQL."""

import re
import json
import hashlib
import logging

import sqlglot
from sqlglot import exp

from services.ddl_utils import normalize_legacy_ddl_comments
from services.table_semantic_cards import semantic_card_from_ddl, strip_semantic_card_from_ddl

from services.query_context import RetrievedContext


DEFAULT_VECTOR_MAX_DISTANCE = 1.2
DEFAULT_SQL_MIN_RELEVANCE = 0.35
logger = logging.getLogger(__name__)


def build_ddl_log_payload(ddl_docs: list[str] | str, *, max_chars: int = 50000) -> dict:
    """Build a bounded, inspectable representation of a DDL retrieval result."""
    ddl_text = _coerce_text(ddl_docs)
    limit = max(1000, int(max_chars))
    return {
        "tables": extract_ranked_table_names_from_ddl(ddl_text),
        "ddl_chars": len(ddl_text),
        "ddl": ddl_text[:limit],
        "ddl_truncated": len(ddl_text) > limit,
    }


def schema_fingerprint(ddl_docs: list[str] | str, table_names: set[str] | None = None) -> str:
    """Return a stable fingerprint, optionally limited to referenced tables."""
    if isinstance(ddl_docs, str):
        docs = _split_ddl_statements(ddl_docs)
    else:
        docs = [normalize_legacy_ddl_comments(str(doc or "")).strip() for doc in ddl_docs or []]
    wanted = {str(name).lower().split(".")[-1] for name in (table_names or set()) if name}
    if wanted:
        docs = [doc for doc in docs if extract_table_names_from_ddl(doc) & wanted]
    normalized = "\n".join(sorted(" ".join(doc.split()).lower() for doc in docs if doc))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16] if normalized else ""


def _first_query_row(value) -> list:
    if not isinstance(value, list) or not value:
        return []
    return list(value[0]) if isinstance(value[0], list) else list(value)


def _query_collection_with_distances(
    vn_instance,
    collection_attr: str,
    question: str,
    *,
    n_results: int = 20,
    where: dict | None = None,
) -> list[dict]:
    """Query Chroma directly so callers can enforce a real distance cutoff."""
    collection = getattr(vn_instance, collection_attr, None)
    if collection is None or not hasattr(collection, "query"):
        return []
    count = collection.count() if hasattr(collection, "count") else n_results
    if not count:
        return []
    query_args = dict(
        query_embeddings=[vn_instance.generate_embedding(question)],
        n_results=max(1, min(int(n_results), int(count))),
        include=["documents", "distances", "metadatas"],
    )
    if where:
        query_args["where"] = where
    result = collection.query(**query_args)
    documents = _first_query_row((result or {}).get("documents"))
    distances = _first_query_row((result or {}).get("distances"))
    metadatas = _first_query_row((result or {}).get("metadatas"))
    ids = _first_query_row((result or {}).get("ids"))
    rows = []
    for index, document in enumerate(documents):
        try:
            distance = float(distances[index])
        except (IndexError, TypeError, ValueError):
            distance = None
        rows.append({
            "id": str(ids[index]) if index < len(ids) else "",
            "document": str(document or ""),
            "distance": distance,
            "metadata": metadatas[index] if index < len(metadatas) and isinstance(metadatas[index], dict) else {},
            "distance_metric": str((getattr(collection, "metadata", None) or {}).get("hnsw:space") or "l2").lower(),
        })
    return rows


def retrieve_related_ddl(
    vn_instance,
    question: str,
    *,
    n_results: int = 20,
    max_distance: float = DEFAULT_VECTOR_MAX_DISTANCE,
):
    """Retrieve DDL candidates and discard weak Chroma vector matches."""
    collection = getattr(vn_instance, "ddl_collection", None)
    if collection is not None and hasattr(collection, "query"):
        try:
            rows = _query_collection_with_distances(
                vn_instance, "ddl_collection", question, n_results=n_results
            )
            return [
                row["document"] for row in rows
                if row["distance"] is not None and row["distance"] <= max_distance
            ]
        except Exception as exc:
            logger.warning("DDL vector retrieval failed closed: %s", exc)
            return []
    try:
        return vn_instance.get_related_ddl(question) or []
    except Exception as exc:
        logger.warning("Legacy DDL retrieval failed: %s", exc)
        return []


PARALLEL_BUSINESS_SEPARATORS = re.compile(r"\s*(?:、|，|,|/|以及|并且|和|及)\s*")


def split_parallel_business_intents(question: str, max_intents: int = 6) -> list[str]:
    """Build focused retrieval queries for enumerated business items.

    The original question is always retained. Focused variants repeat the full
    context and add one highlighted item, so shared dimensions/time constraints
    are not lost while dense retrieval can still see every parallel metric.
    """
    text = " ".join(str(question or "").split()).strip()
    if not text:
        return []
    parts = [part.strip(" ？?;；") for part in PARALLEL_BUSINESS_SEPARATORS.split(text)]
    parts = [part for part in parts if 0 < len(part) <= 40]
    if len(parts) < 2 or len(parts) > max_intents:
        return [text]
    # A conjunction in a long sentence is not necessarily an indicator list.
    # Require at least two compact branches; the complete query remains first.
    compact = [part for part in parts if len(part) <= 18]
    if len(compact) < 2:
        return [text]
    focused = [text]
    seen = {text}
    for part in compact[:max_intents]:
        query = f"{text} 重点业务项：{part}"
        if query not in seen:
            seen.add(query)
            focused.append(query)
    return focused


def retrieve_related_ddl_multi_intent(
    vn_instance,
    question: str,
    *,
    n_results: int = 20,
    max_distance: float = DEFAULT_VECTOR_MAX_DISTANCE,
) -> list[str]:
    """Fuse DDL vector results from the full question and parallel sub-intents."""
    queries = split_parallel_business_intents(question)
    if len(queries) <= 1:
        return retrieve_related_ddl(
            vn_instance, question, n_results=n_results, max_distance=max_distance
        )

    collection = getattr(vn_instance, "ddl_collection", None)
    if collection is None or not hasattr(collection, "query"):
        merged = []
        seen = set()
        for query in queries:
            for doc in retrieve_related_ddl(
                vn_instance, query, n_results=n_results, max_distance=max_distance
            ):
                if doc not in seen:
                    seen.add(doc)
                    merged.append(doc)
        return merged[:n_results]

    try:
        result_sets = []
        for query in queries:
            rows = _query_collection_with_distances(
                vn_instance, "ddl_collection", query, n_results=n_results
            )
            result_sets.append([
                row["document"] for row in rows
                if row.get("distance") is not None and row["distance"] <= max_distance
            ])
        # Round-robin rank fusion guarantees that every metric can contribute
        # a top candidate before generic tables consume the candidate budget.
        merged = []
        seen = set()
        max_depth = max((len(items) for items in result_sets), default=0)
        for rank in range(max_depth):
            for items in result_sets:
                if rank >= len(items) or items[rank] in seen:
                    continue
                seen.add(items[rank])
                merged.append(items[rank])
                if len(merged) >= n_results:
                    return merged
        return merged
    except Exception as exc:
        logger.warning("multi-intent DDL retrieval failed closed: %s", exc)
        return []


def _sql_applicability_where(*, tenant_id: str, data_source_id: str, dialect: str) -> dict:
    clauses = [
        {"review_status": {"$eq": "approved"}},
        {"$or": [
            {"scope": {"$eq": "global"}},
            {"$and": [
                {"scope": {"$eq": "tenant"}},
                {"tenant_id": {"$eq": str(tenant_id)}},
            ]},
        ]},
    ]
    if data_source_id:
        clauses.append({"$or": [
            {"data_source_id": {"$eq": str(data_source_id)}},
            {"data_source_id": {"$eq": "*"}},
        ]})
    normalized_dialect = str(dialect or "").strip().lower()
    if normalized_dialect:
        clauses.append({"$or": [
            {"dialect": {"$eq": normalized_dialect}},
            {"dialect": {"$eq": "generic"}},
        ]})
    return {"$and": clauses}


def _distance_relevance(distance, metric: str) -> float:
    try:
        value = float(distance)
    except (TypeError, ValueError):
        return 0.0
    metric = str(metric or "l2").lower()
    if metric in {"cosine", "ip"}:
        return max(0.0, min(1.0, 1.0 - value))
    return max(0.0, min(1.0, 1.0 - value / 2.0))


def retrieve_similar_question_sql(
    vn_instance,
    question: str,
    *,
    n_results: int = 20,
    max_distance: float = DEFAULT_VECTOR_MAX_DISTANCE,
    store_scope: str = "local",
    tenant_id: str = "",
    data_source_id: str = "",
    dialect: str = "",
) -> list[dict]:
    """Retrieve SQL examples with distance and persisted applicability metadata."""
    collection = getattr(vn_instance, "sql_collection", None)
    if collection is not None and hasattr(collection, "query"):
        try:
            where = _sql_applicability_where(
                tenant_id=tenant_id,
                data_source_id=data_source_id,
                dialect=dialect,
            ) if store_scope == "global" else None
            rows = _query_collection_with_distances(
                vn_instance, "sql_collection", question, n_results=n_results, where=where
            )
            items = []
            for row in rows:
                if row["distance"] is None or row["distance"] > max_distance:
                    continue
                try:
                    parsed = json.loads(row["document"])
                except Exception:
                    continue
                if not isinstance(parsed, dict):
                    continue
                items.append({
                    "id": row["id"],
                    "question": str(parsed.get("question") or ""),
                    "sql": str(parsed.get("sql") or parsed.get("content") or ""),
                    "metadata": row["metadata"],
                    "vector_distance": row["distance"],
                    "vector_relevance": _distance_relevance(row["distance"], row["distance_metric"]),
                    "distance_metric": row["distance_metric"],
                    "store_scope": store_scope,
                })
            return items
        except Exception as exc:
            logger.warning("SQL vector retrieval failed closed (%s): %s", store_scope, exc)
            return []
    try:
        return [{**item, "store_scope": store_scope} for item in (vn_instance.get_similar_question_sql(question) or [])]
    except Exception as exc:
        logger.warning("Legacy SQL retrieval failed (%s): %s", store_scope, exc)
        return []


def upsert_sql_experience(vn_instance, question: str, sql: str, metadata: dict) -> str:
    """Persist a SQL document and its applicability metadata atomically."""
    collection = getattr(vn_instance, "sql_collection", None)
    document = json.dumps({"question": question, "sql": sql}, ensure_ascii=False)
    identity = "|".join(str(metadata.get(key) or "") for key in (
        "scope", "tenant_id", "data_source_id", "dialect"
    ))
    item_id = "sql-" + hashlib.sha256(f"{identity}|{document}".encode("utf-8")).hexdigest()[:24]
    if collection is not None and hasattr(collection, "upsert"):
        clean = {str(key): value for key, value in metadata.items() if value is not None}
        collection.upsert(
            ids=[item_id], documents=[document],
            embeddings=[vn_instance.generate_embedding(document)], metadatas=[clean],
        )
        return item_id
    created_id = vn_instance.train(question=question, sql=sql)
    try:
        set_sql_experience_metadata(vn_instance, str(created_id or ""), metadata)
    except Exception:
        if created_id:
            vn_instance.remove_training_data(id=str(created_id))
        raise
    return str(created_id or "")


def set_sql_experience_metadata(vn_instance, item_id: str, metadata: dict) -> None:
    """Attach applicability metadata to a Vanna SQL training document."""
    collection = getattr(vn_instance, "sql_collection", None)
    if not item_id or collection is None or not hasattr(collection, "update"):
        raise RuntimeError("SQL collection does not support metadata updates")
    clean = {str(key): value for key, value in metadata.items() if value is not None}
    collection.update(ids=[str(item_id)], metadatas=[clean])


def get_sql_experience_metadata(vn_instance, item_id: str) -> dict:
    """Read metadata for one SQL training document, if the store supports it."""
    collection = getattr(vn_instance, "sql_collection", None)
    if not item_id or collection is None:
        return {}
    try:
        result = collection.get(ids=[str(item_id)], include=["metadatas"])
        metadatas = list((result or {}).get("metadatas") or [])
        return dict(metadatas[0]) if metadatas and isinstance(metadatas[0], dict) else {}
    except Exception:
        return {}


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

    schema_synonyms = {
        "城市": {"city", "cityid", "citycode", "cityname"},
        "门店": {"store", "storeid", "storecode", "storename"},
        "省份": {"province", "provinceid", "provincecode", "provincename"},
        "区域": {"area", "region", "district", "districtid", "districtcode", "districtname"},
        "经销商": {"client", "clientid", "clientcode", "clientname"},
        "分销商": {"distributor", "distributorid", "distributorcode", "distributorname"},
        "会员": {"member", "memberid", "membercode", "membername", "userid"},
    }
    for keyword, synonyms in schema_synonyms.items():
        if keyword in text:
            terms.update(synonyms)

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


def _rule_rank_evidence(query: str, doc: str, vector_rank: int | None = None) -> dict:
    """Extract bounded relevance evidence from a business-rule document."""
    text = str(doc or "").strip()
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    first_line = re.sub(r"^\[(?:GLOBAL|USER:[^\]]+|TENANT:[^\]]+)\]\s*", "", first_line)
    title = re.sub(r"^#+\s*", "", first_line).strip()
    if "·" in title:
        title = title.split("·", 1)[1].strip()

    def field(label: str) -> str:
        match = re.search(
            rf"(?:\*\*)?{label}(?:\*\*)?\s*[:：]\s*([^\n]+)",
            text,
            flags=re.IGNORECASE,
        )
        return (match.group(1) if match else "").strip()

    aliases = [
        item.strip()
        for item in re.split(r"[、,，;/；]", field("别名"))
        if item.strip()
    ]
    definition = field("定义")
    dimensions = field("统计维度")
    query_compact = "".join(re.findall(r"[a-z0-9_]+|[一-鿿]+", str(query or "").lower()))

    names = [title, *aliases]
    exact_name_lengths = [
        len(name_compact)
        for name in names
        if (name_compact := "".join(re.findall(r"[a-z0-9_]+|[一-鿿]+", name.lower())))
        and len(name_compact) >= 2
        and name_compact in query_compact
    ]
    title_alias_match = max((_semantic_entry_match(name, query) for name in names), default=0.0)
    return {
        "title": title or first_line or "未命名规则",
        "exact_title_alias": int(bool(exact_name_lengths)),
        "exact_name_length": max(exact_name_lengths, default=0),
        "title_alias_match": title_alias_match,
        "scope_priority": int(text.startswith("[USER:") or text.startswith("[TENANT:")),
        "definition_match": _normalized_query_coverage(query, definition),
        "dimension_match": _normalized_query_coverage(query, dimensions),
        "body_coverage": _normalized_query_coverage(query, text),
        "vector_rank": vector_rank,
    }


def build_rule_log_payload(
    rule_docs: list[str],
    *,
    query: str = "",
    vector_docs: list[str] | None = None,
    snippet_chars: int = 240,
) -> dict:
    """Build a compact rule retrieval payload with inspectable rank evidence."""
    vector_ranks = {doc: index + 1 for index, doc in enumerate(vector_docs or [])}
    rules = []
    for index, doc in enumerate(rule_docs or []):
        evidence = _rule_rank_evidence(query, doc, vector_ranks.get(doc))
        rules.append({
            "rank": index + 1,
            **evidence,
            "snippet": str(doc or "")[:max(80, int(snippet_chars))],
        })
    return {"rule_count": len(rules), "rules": rules}


def _normalized_query_coverage(query: str, text: str) -> float:
    """Return bounded lexical coverage without rewarding repeated weak hits."""
    terms = _build_query_match_terms(query)
    if not terms or not text:
        return 0.0
    normalized_text = text.lower()
    total_weight = sum(len(term) for term in terms)
    matched_weight = sum(len(term) for term in terms if term in normalized_text)
    return round(matched_weight / max(total_weight, 1), 3)


def _semantic_entry_match(entry: str, query: str) -> float:
    """Measure whether a short card entry is expressed by the user query.

    Card entries are usually compact phrases while questions add time words and
    conversational suffixes. Character n-gram recall keeps those additions from
    diluting a clear match, which is especially important for exclusions.
    """
    entry_text = "".join(re.findall(r"[a-z0-9_]+|[一-鿿]+", str(entry or "").lower()))
    query_text = "".join(re.findall(r"[a-z0-9_]+|[一-鿿]+", str(query or "").lower()))
    if not entry_text or not query_text:
        return 0.0
    grams = {
        entry_text[index:index + size]
        for size in (2, 3)
        for index in range(max(0, len(entry_text) - size + 1))
    }
    if not grams:
        return 1.0 if entry_text in query_text else 0.0
    return round(sum(gram in query_text for gram in grams) / len(grams), 3)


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
        item = {
            "id": str(row.get("id", "")),
            "question": question,
            "sql": sql,
        }
        if isinstance(row.get("metadata"), dict) and row.get("metadata"):
            item["metadata"] = row["metadata"]
        if row.get("store_scope"):
            item["store_scope"] = str(row["store_scope"])
        corpus.append(item)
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


def filter_sql_items_by_applicability(
    items: list[dict],
    *,
    tenant_id: str,
    db_name: str,
    dialect: str,
    current_schema_fingerprint: str,
    data_source_id: str = "",
    current_ddl: list[str] | str | None = None,
) -> list[dict]:
    """Hard-filter SQL experiences by scope, database, dialect and schema.

    Legacy records from the current data-source store remain safe because that
    store is already isolated by tenant and source. Unscoped legacy records in
    the platform-global store are deliberately excluded from online prompting;
    they remain visible in knowledge-base administration for migration.
    """
    applicable = []
    normalized_dialect = str(dialect or "").strip().lower()
    normalized_db = str(db_name or "").strip().lower()
    normalized_source_id = str(data_source_id or "").strip()
    for item in items or []:
        metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        store_scope = str(item.get("store_scope") or "local").lower()
        if not metadata:
            if store_scope == "local":
                applicable.append(item)
            continue

        if str(metadata.get("review_status") or "").lower() != "approved":
            continue
        scope = str(metadata.get("scope") or "tenant").lower()
        owner_tenant = str(metadata.get("tenant_id") or "")
        if scope != "global" and owner_tenant != str(tenant_id or ""):
            continue
        item_db = str(metadata.get("db_name") or "").strip().lower()
        if item_db not in {"", "*", normalized_db}:
            continue
        item_source_id = str(metadata.get("data_source_id") or "").strip()
        if item_source_id and item_source_id not in {"*", normalized_source_id}:
            continue
        item_dialect = str(metadata.get("dialect") or "").strip().lower()
        if item_dialect not in {"", "generic", normalized_dialect}:
            continue
        item_schema = str(metadata.get("schema_fingerprint") or "")
        schema_tables = {
            name.strip().lower() for name in str(metadata.get("schema_tables") or "").split(",") if name.strip()
        }
        if item_schema:
            comparable_fingerprint = (
                schema_fingerprint(current_ddl or [], schema_tables)
                if schema_tables and current_ddl is not None
                else current_schema_fingerprint
            )
            if comparable_fingerprint and item_schema != comparable_fingerprint:
                continue
        applicable.append(item)
    return applicable


def rerank_sql_items(
    query: str,
    items: list[dict],
    *,
    max_items: int = 3,
    min_relevance: float = DEFAULT_SQL_MIN_RELEVANCE,
) -> list[dict]:
    """Rerank vector SQL candidates against the current question."""
    normalized_query = normalize_question_text(query)
    ranked = []
    for index, item in enumerate(items or []):
        question = str(item.get("question") or "").strip()
        if not question:
            continue
        lexical = _normalized_query_coverage(query, question)
        exact = normalize_question_text(question) == normalized_query
        has_vector_evidence = item.get("vector_relevance") is not None or item.get("vector_distance") is not None
        vector_relevance = item.get("vector_relevance")
        if vector_relevance is None and has_vector_evidence:
            vector_relevance = _distance_relevance(
                item.get("vector_distance"), item.get("distance_metric") or "l2"
            )
        relevance = 1.0 if exact else (
            0.55 * lexical + 0.45 * float(vector_relevance or 0.0)
            if has_vector_evidence else lexical
        )
        if relevance < min_relevance:
            continue
        ranked.append((relevance, lexical, -index, {**item, "retrieval_relevance": round(relevance, 3)}))
    ranked.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    return [row[3] for row in ranked[:max_items]]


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


def _collection_payload(collection) -> tuple[list, list, list]:
    try:
        data = collection.get(include=["documents", "metadatas"])
    except TypeError:
        data = collection.get()
    documents = list((data or {}).get("documents") or [])
    ids = list((data or {}).get("ids") or [])
    if len(ids) < len(documents):
        ids.extend("" for _ in range(len(documents) - len(ids)))
    metadatas = list((data or {}).get("metadatas") or [])
    if len(metadatas) < len(documents):
        metadatas.extend({} for _ in range(len(documents) - len(metadatas)))
    return documents, ids, metadatas


def load_training_records_from_collections(vn_instance, training_type: str | None = None) -> list[dict]:
    """Read Vanna training records without one bad collection breaking all data.

    Vanna stores SQL examples as JSON strings, while DDL and documentation are
    stored as plain text. Its built-in get_training_data() parses every SQL
    document eagerly; one malformed legacy SQL document can therefore prevent
    callers from reading unrelated DDL or documentation. This reader preserves
    valid rows and exposes malformed SQL rows so they can be deleted by id.
    """
    records: list[dict] = []

    def wants(kind: str) -> bool:
        return training_type is None or training_type == kind

    if wants("sql"):
        collection = getattr(vn_instance, "sql_collection", None)
        if collection is not None:
            try:
                documents, ids, metadatas = _collection_payload(collection)
                for doc, item_id, metadata in zip(documents, ids, metadatas):
                    raw_doc = str(doc or "").strip()
                    row = {
                        "id": item_id,
                        "question": "",
                        "content": raw_doc,
                        "training_data_type": "sql",
                        "metadata": metadata if isinstance(metadata, dict) else {},
                    }
                    try:
                        parsed = json.loads(raw_doc)
                        if isinstance(parsed, dict):
                            row["question"] = str(parsed.get("question") or "")
                            row["content"] = str(parsed.get("sql") or parsed.get("content") or "")
                        else:
                            row["training_data_error"] = "SQL training document is not a JSON object"
                    except Exception as exc:
                        row["training_data_error"] = f"Malformed SQL training JSON: {exc}"
                    records.append(row)
            except Exception:
                pass

    if wants("ddl"):
        collection = getattr(vn_instance, "ddl_collection", None)
        if collection is not None:
            try:
                documents, ids, _ = _collection_payload(collection)
                for doc, item_id in zip(documents, ids):
                    content = normalize_legacy_ddl_comments(str(doc or "").strip())
                    if not content:
                        continue
                    records.append({
                        "id": item_id,
                        "question": "",
                        "content": content,
                        "training_data_type": "ddl",
                        **extract_ddl_object_metadata(content),
                    })
            except Exception:
                pass

    if wants("documentation"):
        collection = getattr(vn_instance, "documentation_collection", None)
        if collection is not None:
            try:
                documents, ids, _ = _collection_payload(collection)
                records.extend({
                    "id": item_id,
                    "question": "",
                    "content": str(doc or "").strip(),
                    "training_data_type": "documentation",
                } for doc, item_id in zip(documents, ids) if str(doc or "").strip())
            except Exception:
                pass

    if records or any(
        getattr(vn_instance, attr, None) is not None
        for attr in ("sql_collection", "ddl_collection", "documentation_collection")
    ):
        return records

    try:
        df = vn_instance.get_training_data()
        if df is None or df.empty:
            return []
        if training_type and "training_data_type" in df.columns:
            df = df[df["training_data_type"] == training_type]
        if df is None or df.empty:
            return []
        fallback_records = df.fillna("").to_dict(orient="records")
        for row in fallback_records:
            if row.get("training_data_type") == "ddl":
                row.update(extract_ddl_object_metadata(row.get("content", "")))
        return fallback_records
    except Exception:
        return []


def _load_keyword_docs_from_training_data(tenant_vn, username: str, tenant_id: str | None = None) -> list[str]:
    """Load documentation entries from Vanna training data."""
    try:
        collection = getattr(tenant_vn, "documentation_collection", None)
        if collection is not None:
            data = collection.get()
            docs = [
                str(doc).strip()
                for doc in (data or {}).get("documents", [])
                if str(doc).strip()
            ]
            if docs:
                return _filter_rule_docs_by_scope(docs, username, tenant_id)
    except Exception:
        pass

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
        collection = getattr(tenant_vn, "ddl_collection", None)
        if collection is not None:
            data = collection.get()
            docs = [
                normalize_legacy_ddl_comments(str(doc).strip())
                for doc in (data or {}).get("documents", [])
                if str(doc).strip()
            ]
            if docs:
                return docs
    except Exception:
        pass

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


DDL_SOURCE_PATTERN = (
    r"CREATE\s+"
    r"(?:OR\s+REPLACE\s+)?"
    r"(?:(?:TEMPORARY|TEMP)\s+)?"
    r"(?:(?:MATERIALIZED\s+)?VIEW|TABLE)"
)

DDL_OBJECT_PATTERN = (
    r"CREATE\s+"
    r"(?:OR\s+REPLACE\s+)?"
    r"(?:(?:TEMPORARY|TEMP)\s+)?"
    r"(?P<object_type>(?:MATERIALIZED\s+)?VIEW|TABLE)\s+"
    r"(?:IF\s+NOT\s+EXISTS\s+)?"
    r"(?P<object_name>(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?"
    r"[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?)"
)


def _normalize_source_name(name: str) -> str:
    """Return the unqualified lower-case table/view name used for matching."""
    return str(name or "").strip().strip("`\"[]").lower().split(".")[-1].strip("`\"[]")


def extract_ddl_object_metadata(ddl_text: str) -> dict:
    """Extract table/view metadata from a CREATE TABLE/VIEW DDL document."""
    match = re.search(DDL_OBJECT_PATTERN, _coerce_text(ddl_text), flags=re.IGNORECASE)
    if not match:
        return {"object_type": "", "object_name": ""}

    raw_type = (match.group("object_type") or "").upper()
    object_type = "view" if "VIEW" in raw_type else "table"
    return {
        "object_type": object_type,
        "object_name": _normalize_source_name(match.group("object_name")),
    }


def extract_table_names_from_ddl(ddl_text: str) -> set[str]:
    """Extract queryable source names from CREATE TABLE/VIEW DDL text."""
    ddl_text = _coerce_text(ddl_text)
    if not ddl_text:
        return set()
    names = set()
    for match in re.finditer(
        DDL_SOURCE_PATTERN + r"\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?"
        r"[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?",
        ddl_text,
        flags=re.IGNORECASE,
    ):
        normalized = _normalize_source_name(match.group(1))
        if normalized:
            names.add(normalized)
    return names


def extract_ranked_table_names_from_ddl(ddl_text: str) -> list[str]:
    """Extract table/view names in document order, preserving retrieval rank."""
    text = _coerce_text(ddl_text)
    names = []
    seen = set()
    for match in re.finditer(
        DDL_SOURCE_PATTERN + r"\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?"
        r"[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?",
        text,
        flags=re.IGNORECASE,
    ):
        name = _normalize_source_name(match.group(1))
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _split_ddl_statements(ddl_text: str) -> list[str]:
    """Split a retrieval payload into individual CREATE TABLE/VIEW statements."""
    text = normalize_legacy_ddl_comments(_coerce_text(ddl_text)).strip()
    if not text:
        return []
    chunks = re.split(
        rf"(?=^\s*{DDL_SOURCE_PATTERN}\b)",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    return [chunk.strip() for chunk in chunks if extract_table_names_from_ddl(chunk)]


def rank_ddl_candidates(
    query: str,
    vector_ddl: str,
    ddl_corpus: list[str],
    supplemental_table_names: set[str] | None = None,
    required_table_names: set[str] | None = None,
) -> list[dict]:
    """Fuse DDL candidates by table and rank them using independent evidence.

    Vanna's DDL API intentionally returns semantic *candidates*, not verified
    table choices.  Ranking at table granularity prevents a long, noisy vector
    result from consuming the whole prompt before rule- or SQL-derived tables
    can be considered.
    """
    supplemental = {
        normalized
        for name in supplemental_table_names or set()
        if (normalized := _normalize_source_name(name))
    }
    required = {
        normalized
        for name in required_table_names or set()
        if (normalized := _normalize_source_name(name))
    }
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
        table_name = sorted(item["tables"])[0]
        card = semantic_card_from_ddl(text, table_name=table_name)
        physical_text = strip_semantic_card_from_ddl(text)
        # DDL columns describe what values exist, not what business fact a row
        # represents. Rank by table-level semantics first; use schema coverage
        # only as the final tie-breaker for legacy tables without a card.
        positive_entries = [
            str(card.get(field) or "")
            for field in ("business_name", "description", "grain")
            if card.get(field)
        ]
        for field in ("aliases", "use_cases", "metrics", "dimensions"):
            positive_entries.extend(card.get(field) or [])
        exclusions = list(card.get("exclusions") or [])
        semantic_match = max(
            (_semantic_entry_match(entry, query) for entry in positive_entries),
            default=0.0,
        )
        exclusion_match = max(
            (
                max(
                    _semantic_entry_match(entry, query),
                    _semantic_entry_match(query, entry),
                )
                for entry in exclusions
            ),
            default=0.0,
        )
        semantic_fit = round(semantic_match - exclusion_match, 3)
        schema_coverage = _normalized_query_coverage(query, physical_text)
        supplemental_hit = bool(item["tables"] & supplemental)
        required_hit = bool(item["tables"] & required)
        hard_excluded = (
            exclusion_match >= 0.35
            and exclusion_match > semantic_match
            and not required_hit
        )
        ranked.append({
            **item,
            "supplemental": supplemental_hit,
            "required": required_hit,
            "semantic_match": semantic_match,
            "exclusion_match": exclusion_match,
            "semantic_fit": semantic_fit,
            "schema_coverage": schema_coverage,
            "hard_excluded": hard_excluded,
        })

    ranked = [
        item for item in ranked
        if not item["hard_excluded"]
        and (
            item["semantic_match"] > 0
            or item["schema_coverage"] > 0
            or item["supplemental"]
            or "vector" in item["sources"]
        )
    ]
    ranked.sort(
        key=lambda item: (
            -int(item["required"]),
            -item["semantic_fit"],
            -int(item["supplemental"]),
            -item["schema_coverage"],
            -int("vector" in item["sources"]),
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
    required_table_names: set[str] | None = None,
) -> str:
    """Merge vector candidates with table-level semantics and trusted hints.

    Semantic-card applicability is the primary relevance signal. Supplemental
    names bridge rules to physical tables, while required names reserve Top-K
    capacity for strong rules or applicable SQL experience. Raw schema-field
    coverage is bounded and only resolves otherwise comparable legacy tables.
    """
    ranked = rank_ddl_candidates(
        query=query,
        vector_ddl=vector_ddl,
        ddl_corpus=ddl_corpus,
        supplemental_table_names=supplemental_table_names,
        required_table_names=required_table_names,
    )
    return "\n\n".join(item["ddl"] for item in ranked[:max_items]).strip()


def hybrid_retrieve_rule_docs(
    query: str,
    vector_docs: list[str],
    keyword_corpus_docs: list[str],
    max_items: int = 8,
) -> list[str]:
    """Rank rules by their semantic structure instead of repeated body terms."""
    vector_ranks = {doc: index + 1 for index, doc in enumerate(vector_docs or [])}
    merged_docs = list(dict.fromkeys((vector_docs or []) + (keyword_corpus_docs or [])))
    reranked = []
    for original_rank, doc in enumerate(merged_docs):
        evidence = _rule_rank_evidence(query, doc, vector_ranks.get(doc))
        has_lexical_evidence = any(
            evidence[key] > 0
            for key in (
                "exact_title_alias",
                "title_alias_match",
                "definition_match",
                "dimension_match",
                "body_coverage",
            )
        )
        if not has_lexical_evidence and doc not in vector_ranks:
            continue
        vector_rank = evidence["vector_rank"]
        rank_key = (
            evidence["exact_title_alias"],
            evidence["exact_name_length"],
            evidence["title_alias_match"],
            evidence["scope_priority"],
            evidence["definition_match"],
            int(vector_rank is not None),
            -(vector_rank or 10**9),
            evidence["dimension_match"],
            evidence["body_coverage"],
            -original_rank,
        )
        reranked.append((rank_key, doc))

    reranked.sort(key=lambda item: item[0], reverse=True)
    if reranked and reranked[0][0][0] == 1:
        # An exact metric/alias hit is decisive. Keeping weak rules merely because
        # they share a dimension (for example "经销商") pollutes both the prompt
        # and the downstream table supplements.
        reranked = [item for item in reranked if item[0][0] == 1]
    return [doc for _, doc in reranked[:max_items]]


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
