"""Use an LLM to narrow RAG table candidates to the minimum useful set."""

from __future__ import annotations

import json
import re

import sqlglot
from sqlglot import exp

from services.ddl_utils import normalize_legacy_ddl_comments
from services.table_semantic_cards import semantic_card_from_ddl


def enrich_source_candidates(ddl: str, candidates: list[dict], dialect: str = "") -> list[dict]:
    """Attach bounded column context for selection without exposing it publicly."""
    columns_by_table: dict[str, list[str]] = {}
    cards_by_table: dict[str, dict] = {}
    parse_ddl = normalize_legacy_ddl_comments(ddl or "")
    for statement in sqlglot.parse(parse_ddl, read=dialect or None, error_level="ignore"):
        if not isinstance(statement, exp.Create):
            continue
        schema = statement.this
        table = schema.this if isinstance(schema, exp.Schema) else schema
        name = str(getattr(table, "name", "") or "").lower()
        if name:
            columns_by_table[name] = [
                column.name for column in statement.find_all(exp.ColumnDef) if column.name
            ][:30]
    for block in re.split(r"(?=\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW)\b)", ddl or "", flags=re.I):
        match = re.search(
            r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW)\s+"
            r"(?:IF\s+NOT\s+EXISTS\s+)?(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?"
            r"[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?",
            block,
            flags=re.I,
        )
        if match:
            name = match.group(1).lower()
            card = semantic_card_from_ddl(block, table_name=name)
            if any(card.get(field) for field in ("business_name", "description", "use_cases", "exclusions", "metrics", "dimensions", "joins")):
                cards_by_table[name] = card
    enriched = []
    for candidate in candidates:
        key = str(candidate.get("source_key") or "")
        normalized_key = key.lower().split(".")[-1]
        enriched.append({
            **candidate,
            "selection_columns": columns_by_table.get(normalized_key, []),
            "semantic_card": cards_by_table.get(normalized_key, {}),
        })
    return enriched


def _extract_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        raise ValueError("模型未返回 JSON")
    value = json.loads(match.group())
    if not isinstance(value, dict):
        raise ValueError("模型返回格式错误")
    return value


def _fallback_selection(candidates: list[dict], forced_tables: set[str], max_sources: int) -> list[dict]:
    forced_lower = {str(name).lower().split(".")[-1] for name in forced_tables}
    forced = [item for item in candidates if str(item.get("source_key", "")).lower().split(".")[-1] in forced_lower]
    remaining = [item for item in candidates if item not in forced]
    selected = (forced + remaining)[:max_sources]
    return [{
        **item,
        "status": "selected",
        "confidence": 0.45,
        "reason": "LLM 精选暂不可用；根据业务规则与 RAG 相关度保留的最小候选，生成 SQL 后会再次核对。",
        "usage": {"selection": "fallback", "required_for": "待 SQL 交叉验证"},
    } for item in selected]


def select_relevant_sources_fast(
    *,
    candidates: list[dict],
    forced_tables: set[str] | None = None,
    forbidden_tables: set[str] | None = None,
    max_sources: int = 3,
) -> list[dict]:
    """Select preview candidates locally without adding an LLM round trip.

    Hybrid RAG has already ranked ``candidates``. Business-rule-required tables
    are promoted, forbidden tables are removed, and the final generated SQL
    remains the authority that confirms the actual source set.
    """
    forced_tables = forced_tables or set()
    forbidden_lower = {str(name).lower().split(".")[-1] for name in (forbidden_tables or set())}
    forced_lower = {str(name).lower().split(".")[-1] for name in forced_tables}
    allowed = [
        item for item in candidates
        if str(item.get("source_key", "")).lower().split(".")[-1] not in forbidden_lower
    ]
    required = [
        item for item in allowed
        if str(item.get("source_key", "")).lower().split(".")[-1] in forced_lower
    ]
    ranked = required + [item for item in allowed if item not in required]
    selected = ranked[:max(1, max_sources)]
    return [{
        **item,
        "status": "selected",
        "confidence": 1.0 if item in required else 0.6,
        "reason": (
            "该来源由已审核业务规则明确要求参与本次计算。"
            if item in required
            else "根据 RAG 相关度优先用于快速预览，生成 SQL 后会再次核对实际用途。"
        ),
        "usage": {
            "selection": "business_rule" if item in required else "rag_fast_path",
            "required_for": "业务口径" if item in required else "待 SQL 交叉验证",
        },
    } for item in selected]


def select_relevant_sources(
    *,
    client,
    model: str,
    question: str,
    candidates: list[dict],
    forced_tables: set[str] | None = None,
    forbidden_tables: set[str] | None = None,
    max_sources: int = 3,
    max_relevant_fields: int = 12,
) -> tuple[list[dict], object | None]:
    """Use the LLM to filter RAG candidates down to the minimal useful set.

    The output is strictly a subset of ``candidates``: the LLM can only pick
    ``source_key`` values that already exist in the RAG recall, so the selected
    set is by construction the *intersection* of RAG recall and LLM selection.
    Callers then verify the final generated SQL against this intersection to
    produce the triple intersection (RAG ∩ LLM ∩ SQL). When the LLM call fails,
    a deterministic fallback still stays inside the RAG candidate set.
    """
    if not candidates:
        return [], None
    forced_tables = forced_tables or set()
    forbidden_lower = {str(name).lower().split(".")[-1] for name in (forbidden_tables or set())}
    allowed = [
        item for item in candidates
        if str(item.get("source_key", "")).lower().split(".")[-1] not in forbidden_lower
    ]
    if not allowed:
        return [], None

    candidate_limit = max(12, min(int(max_sources), 20))
    candidate_payload = [{
        "source_key": item.get("source_key"),
        "business_name": (item.get("semantic_card") or {}).get("business_name") or item.get("display_name"),
        "source_type": item.get("source_type"),
        "columns": item.get("selection_columns", [])[:30],
        "semantic_card": {
            key: (item.get("semantic_card") or {}).get(key)
            for key in ("description", "grain", "aliases", "use_cases", "exclusions", "metrics", "dimensions", "joins")
            if (item.get("semantic_card") or {}).get(key)
        },
        "required_by_rule": str(item.get("source_key", "")).lower().split(".")[-1]
            in {str(name).lower().split(".")[-1] for name in forced_tables},
    } for item in allowed[:candidate_limit]]
    max_relevant_fields = max(1, min(int(max_relevant_fields), 30))
    prompt = f"""
你是企业数据分析系统中的“来源与字段选择器”。你的任务是从候选表中快速找出回答用户问题真正需要的最小表集合，并为每张表挑出最相关的展示字段。

用户问题：{question}
候选来源：{json.dumps(candidate_payload, ensure_ascii=False)}

规则：
1. 先拆解用户问题中的业务对象、指标、维度、筛选条件、时间条件和关联关系，再逐表判断。
2. 只选择真正参与取数、过滤、分组、排序、关联或业务口径计算的表。
3. 必需的关联桥表必须保留；只提供无关描述、技术审计或重复信息的表必须排除。
   语义卡中 exclusions 命中当前问题时必须排除该表，除非它同时被 required_by_rule 明确要求。
4. 最多选择 {max_sources} 张；一张表足够时只选一张。
5. 只能使用候选中的 source_key，禁止创造表名；只能使用对应 columns 中原样存在的字段名。
6. relevant_fields 最多返回 {max_relevant_fields} 个，按相关性从高到低排列：
   - 必须优先覆盖本题的核心指标字段、统计口径字段、分组维度字段和筛选字段；
   - 不要泛选整张表字段，不要选择与本题无关的字段； 主键、ID、编号、租户隔离字段、删除标记默认不选，除非它们直接参与本题的关联或过滤。
7. 如果字段名是英文、缩写或不直观名称，须依据字段结构和语义卡中的明确证据选择；不得仅凭名称相似就补造字段含义。
   例如 `UserType` 只能认定为“用户类型”，没有语义卡明确说明时不得当作“会员等级”；`Status`、`Category`、`Level` 等泛化字段同理。
   当核心指标或维度在单表中没有明确字段证据时，应保留可通过 ID 关联补充该维度的候选主表，不得声称当前单表已经具备该维度。
8. reason 只能陈述 columns 或 semantic_card 能直接支持的事实，使用业务人员能理解的一句话，不写 SQL；required_for 只写“指标/维度/筛选/时间/关联/口径”中的一个或多个。

只输出 JSON：
{{"sources":[{{"source_key":"候选表名","relevant_fields":["字段名"],"reason":"为何确实需要","required_for":"指标/筛选/关联","confidence":0.0}}]}}
""".strip()
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
        )
        payload = _extract_json(response.choices[0].message.content or "")
        chosen = payload.get("sources") or []
        by_key = {str(item.get("source_key", "")).lower(): item for item in allowed}
        selected = []
        seen = set()
        for choice in chosen:
            key = str(choice.get("source_key") or "")
            normalized = key.lower()
            if normalized not in by_key or normalized in seen:
                continue
            seen.add(normalized)
            candidate = by_key[normalized]
            available_fields = {str(field).lower(): str(field) for field in candidate.get("selection_columns", [])}
            matched_fields = []
            for field in choice.get("relevant_fields") or []:
                actual = available_fields.get(str(field).lower())
                if actual and actual not in matched_fields:
                    matched_fields.append(actual)
            selected.append({
                **candidate,
                "matched_fields": matched_fields[:max_relevant_fields],
                "status": "selected",
                "confidence": max(0.0, min(float(choice.get("confidence", 0.7)), 1.0)),
                "reason": str(choice.get("reason") or "经问题语义和字段结构分析，该来源参与本次取数。")[:500],
                "usage": {
                    "selection": "llm",
                    "required_for": str(choice.get("required_for") or "回答当前问题")[:200],
                },
            })
            if len(selected) >= max_sources:
                break
        forced_lower = {str(name).lower().split(".")[-1] for name in forced_tables}
        for candidate in allowed:
            table_key = str(candidate.get("source_key", "")).lower().split(".")[-1]
            if table_key in forced_lower and str(candidate.get("source_key", "")).lower() not in seen:
                selected.insert(0, {
                    **candidate, "status": "selected", "confidence": 1.0,
                    "reason": "该来源由已审核业务规则明确要求参与本次计算。",
                    "usage": {"selection": "business_rule", "required_for": "业务口径"},
                })
        selected = selected[:max_sources]
        if not selected:
            return _fallback_selection(allowed, forced_tables, max_sources), response
        return selected, response
    except Exception:
        return _fallback_selection(allowed, forced_tables, max_sources), None


def tables_used_by_sql(sql: str, dialect: str = "") -> set[str]:
    try:
        expression = sqlglot.parse_one(sql or "", read=dialect or None)
    except Exception:
        return set()
    cte_names = {str(cte.alias_or_name).lower() for cte in expression.find_all(exp.CTE)}
    return {
        str(table.name).lower()
        for table in expression.find_all(exp.Table)
        if table.name and str(table.name).lower() not in cte_names
    }


def sources_for_sql(candidates: list[dict], sql: str, dialect: str = "") -> list[dict]:
    used = tables_used_by_sql(sql, dialect)
    return [{
        **candidate,
        "status": "confirmed",
        "confidence": 1.0,
        "reason": (
            candidate.get("reason")
            if candidate.get("status") == "selected"
            else "SQL 生成与安全审查确认该来源实际参与本次取数。"
        ),
        "usage": {**(candidate.get("usage") or {}), "sql_verified": True},
    } for candidate in candidates if str(candidate.get("source_key", "")).lower().split(".")[-1] in used]


def actual_sources_for_sql(
    candidates: list[dict],
    sql: str,
    dialect: str = "",
    *,
    can_view_physical: bool = False,
) -> list[dict]:
    """Return every physical table referenced by the validated SQL.

    Prefer RAG-discovered metadata so the UI keeps meaningful table comments.
    If SQL uses a table outside the discovery/selection set, synthesize a
    confirmed source instead of allowing the completed answer to show no
    provenance at all. Physical identifiers remain hidden from users without
    schema permission.
    """
    used = tables_used_by_sql(sql, dialect)
    confirmed = sources_for_sql(candidates, sql, dialect)
    matched = {
        str(source.get("source_key") or "").lower().split(".")[-1]
        for source in confirmed
    }
    missing = sorted(used - matched)
    for index, table_name in enumerate(missing, start=1):
        confirmed.append({
            "source_key": table_name,
            "internal_physical_name": table_name,
            "physical_name": table_name if can_view_physical else None,
            "display_name": table_name if can_view_physical else f"实际取数来源 {index}",
            "source_type": "table",
            "reason": "SQL 生成与安全审查确认该来源实际参与本次取数。",
            "matched_fields": [],
            "confidence": 1.0,
            "usage": {"selection": "sql_actual", "sql_verified": True},
            "status": "confirmed",
            "preview_status": "pending",
        })
    return confirmed
