"""
知识库管理路由模块。

提供 AI 知识库的 CRUD 操作和语义检索功能：
- 训练数据管理（问答对、DDL、业务规则文档）
- 企业/全局业务规则的录入与检索
- 知识库内容的语义搜索
"""

import json
import re
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Depends, Query
from openai import OpenAI
from sqlalchemy.orm import Session
import sqlglot

from schemas.payloads import TrainRequest, DocRequest, KnowledgeValidationRequest
from core.state import app_state
from core.security import get_current_user
from core.db import get_db
from core.models import Tenant, TableSemanticCard
from core.tenant_isolation import resolve_tenant_customer_id
from core.config import get_default_tenant_settings, get_effective_tenant_settings, get_platform_settings

from routers.database import _connect_with_source_config
from services.rag_retriever import (
    MYSQL_ONLY_SQL_PATTERNS,
    _filter_rule_docs_by_scope,
    _load_ddl_docs_from_training_data,
    build_sql_search_corpus,
    extract_sql_table_names,
    filter_rule_docs_by_relevance,
    filter_sql_items_by_relevance,
    get_sql_experience_metadata,
    load_training_records_from_collections,
    merge_sql_search_items,
    filter_sql_items_by_applicability,
    retrieve_similar_question_sql,
    schema_fingerprint,
    set_sql_experience_metadata,
    upsert_sql_experience,
)
from services.chat_support import bump_rag_knowledge_revision

router = APIRouter()


def _clean_doc_prefix(content: str) -> str:
    return re.sub(r"^\[(?:GLOBAL|USER:[^\]]+|TENANT:[^\]]+)\]\s*", "", content or "", flags=re.IGNORECASE).strip()


def _normalize_training_text(value) -> str:
    return str(value or "").strip()


def _find_training_row_id(training_rows: list[dict], training_type: str, *, question: str = "", content: str = "") -> str:
    normalized_question = _normalize_training_text(question)
    normalized_content = _normalize_training_text(content)
    normalized_clean_content = _clean_doc_prefix(normalized_content)

    for row in training_rows:
        if row.get("training_data_type") != training_type:
            continue

        row_question = _normalize_training_text(row.get("question"))
        row_content = _normalize_training_text(row.get("content"))
        row_clean_content = _clean_doc_prefix(row_content)

        if training_type == "sql" and row_question == normalized_question and row_content == normalized_content:
            return str(row.get("id", ""))
        if training_type == "documentation" and (
            row_content == normalized_content or row_clean_content == normalized_clean_content
        ):
            return str(row.get("id", ""))

    return ""


def _coerce_ddl_list(raw_ddl) -> list[str]:
    if raw_ddl is None:
        return []
    if isinstance(raw_ddl, str):
        return [raw_ddl] if raw_ddl.strip() else []
    if isinstance(raw_ddl, list):
        return [str(item) for item in raw_ddl if str(item).strip()]
    return [str(raw_ddl)] if str(raw_ddl).strip() else []


def _training_records(vn_instance, training_type: str | None = None) -> list[dict]:
    return load_training_records_from_collections(vn_instance, training_type)


def _has_training_record(vn_instance, train_id: str) -> bool:
    return any(str(row.get("id", "")) == str(train_id) for row in _training_records(vn_instance))


def _sql_metadata_visible(metadata: dict, current_user: dict) -> bool:
    """Enforce ownership for records held in the shared SQL collection."""
    if current_user.get("role") == "platform_admin":
        return not metadata or str(metadata.get("scope") or "").lower() == "global"
    if not metadata:
        return False
    scope = str(metadata.get("scope") or "tenant").lower()
    return scope == "global" or (
        scope == "tenant" and str(metadata.get("tenant_id") or "") == str(current_user.get("tenant_id") or "")
    )


def _can_mutate_sql_metadata(metadata: dict, current_user: dict) -> bool:
    if current_user.get("role") == "platform_admin":
        return True
    return bool(metadata) and str(metadata.get("scope") or "tenant").lower() == "tenant" and (
        str(metadata.get("tenant_id") or "") == str(current_user.get("tenant_id") or "")
    )


def get_business_kb_instance(tenant_id: str):
    """Return the tenant-level business knowledge store."""
    return app_state.get_business_kb_vn(tenant_id)


def get_global_business_kb_instance():
    """Return the platform-level global business knowledge store."""
    return app_state.get_global_business_kb_vn()


def get_global_sql_kb_instance():
    """Return the platform-level standard SQL sample store."""
    return app_state.get_global_sql_vn()


def _merge_training_rows(*row_groups: list[dict]) -> list[dict]:
    seen = set()
    merged = []
    for rows in row_groups:
        for row in rows or []:
            training_type = str(row.get("training_data_type", ""))
            row_id = str(row.get("id", ""))
            if row_id:
                key = (training_type, row_id)
            else:
                key = (
                    training_type,
                    _normalize_training_text(row.get("question")),
                    _normalize_training_text(row.get("content") or row.get("sql")),
                )
            if key in seen:
                continue
            seen.add(key)
            merged.append(row)
    return merged


def _extract_table_name_from_ddl(ddl: str) -> str:
    match = re.search(r"CREATE\s+(?:TABLE|VIEW)\s+([^\s(]+)", ddl or "", re.IGNORECASE)
    return match.group(1).strip("`\"'[]") if match else ""


def _related_ddl_for_item(real_vn, query_text: str, sql: str = "", max_items: int = 5) -> list[str]:
    ddl_docs = _load_ddl_docs_from_training_data(real_vn)
    related = []

    try:
        related.extend(_coerce_ddl_list(real_vn.get_related_ddl(question=query_text or sql)))
    except Exception:
        pass

    if sql:
        sql_tables = {t.lower() for t in extract_sql_table_names(sql)}
        for ddl in ddl_docs:
            ddl_table = _extract_table_name_from_ddl(ddl).lower()
            if ddl_table and ddl_table in sql_tables:
                related.append(ddl)

    seen = set()
    deduped = []
    for ddl in related:
        key = ddl.strip()
        if key and key not in seen:
            seen.add(key)
            deduped.append(key)

    return deduped[:max_items]


def _get_default_llm_client(tenant: Tenant, platform_settings: dict | None = None) -> tuple[OpenAI, str]:
    settings = get_effective_tenant_settings(tenant.settings if tenant else None, platform_settings)
    saved_llms = settings.get("saved_llms", [])
    default_id = settings.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm.get("id") == default_id), None)
    if not target_llm and saved_llms:
        target_llm = saved_llms[0]
    if not target_llm:
        raise HTTPException(status_code=400, detail="未检测到默认大模型配置，请先在中央控制台添加模型")
    return OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"]), target_llm["model"]


def _extract_json_object(content: str) -> dict:
    json_match = re.search(r"\{.*\}", content or "", re.DOTALL)
    if not json_match:
        return {
            "status": "warning",
            "summary": "模型未返回 JSON，无法结构化解析校验结果",
            "issues": [{"severity": "medium", "category": "format", "message": content or "空响应"}],
        }
    return json.loads(json_match.group())


def _sqlglot_dialect(dialect: str) -> str:
    return {
        "postgresql": "postgres",
        "sqlserver": "tsql",
    }.get((dialect or "").lower(), dialect or "mysql")


def _local_sql_findings(sql: str, dialect: str) -> list[dict]:
    findings = []
    try:
        sqlglot.parse_one(sql or "", read=_sqlglot_dialect(dialect))
    except Exception as e:
        findings.append({
            "severity": "high",
            "category": "sql_syntax",
            "message": f"本地 SQL 解析失败：{str(e)}",
            "suggestion": f"请按 {dialect} 方言修正 SQL 语法",
        })

    if (dialect or "").lower() == "clickhouse":
        for pattern in MYSQL_ONLY_SQL_PATTERNS:
            if re.search(pattern, sql or "", flags=re.IGNORECASE | re.DOTALL):
                findings.append({
                    "severity": "high",
                    "category": "dialect_conflict",
                    "message": "检测到疑似 MySQL 专属函数或写法，与 ClickHouse 数据源存在冲突",
                    "suggestion": "请替换为 ClickHouse 等价函数或语法",
                })
                break

    return findings


def _call_validation_llm(
    client: OpenAI,
    model: str,
    kind: str,
    item: dict,
    dialect: str,
    related_ddl: list[str],
    local_findings: list[dict],
) -> dict:
    ddl_text = "\n\n".join(related_ddl) if related_ddl else "未召回到相关表或视图结构定义。"
    local_text = json.dumps(local_findings, ensure_ascii=False) if local_findings else "[]"

    if kind == "docs":
        subject = f"业务规则或术语定义：\n{item.get('content', '')}"
        focus = (
            "重点检查：规则是否引用了不存在的表/视图/字段；"
            "规则口径是否与字段类型、字段含义、表关系冲突；是否缺少过滤范围、"
            "时间口径、聚合口径、租户/客户隔离等必要条件；表达是否存在歧义。"
        )
    else:
        subject = f"典型提问：\n{item.get('question', '')}\n\n标准 SQL：\n{item.get('sql', '')}"
        focus = (
            "重点检查：SQL 语法是否符合当前数据源方言；是否引用了不存在的表/视图/字段；"
            "是否存在 MySQL/ClickHouse/PostgreSQL/SQLServer 等跨方言写法冲突；SQL 是否与典型提问语义不一致。"
        )

    prompt = f"""
你是资深数据治理与 Text2SQL 知识库审查专家。
请根据业务知识条目、当前数据源方言和相关表结构定义做自动校验。

当前数据源方言：{dialect}

{focus}

本地预检查发现：
{local_text}

相关表或视图结构定义：
{ddl_text}

待校验条目：
{subject}

只输出 JSON，不要输出解释性文字。格式如下：
{{
  "status": "pass|warning|fail",
  "summary": "一句话总结",
  "related_assets": ["表或视图名称"],
  "issues": [
    {{
      "severity": "low|medium|high",
      "category": "schema_conflict|missing_rule|sql_syntax|dialect_conflict|ambiguity|other",
      "message": "问题描述",
      "evidence": "来自规则/SQL/DDL的依据",
      "suggestion": "修复建议"
    }}
  ]
}}
"""

    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    payload = _extract_json_object(resp.choices[0].message.content or "")
    issues = payload.get("issues")
    if not isinstance(issues, list):
        issues = []
    if local_findings:
        issues = local_findings + issues
    status = payload.get("status") or ("fail" if any(i.get("severity") == "high" for i in issues) else "pass")
    return {
        "status": status,
        "summary": str(payload.get("summary") or ""),
        "related_assets": payload.get("related_assets") if isinstance(payload.get("related_assets"), list) else [],
        "issues": issues,
    }


def _save_validation_record(
    db: Session,
    tenant: Tenant,
    kind: str,
    dialect: str,
    items: list[dict],
    active_db: str,
) -> dict:
    issue_count = sum(len(item.get("issues") or []) for item in items)
    failed_count = sum(1 for item in items if item.get("status") == "fail")
    warning_count = sum(1 for item in items if item.get("status") == "warning")
    record = {
        "record_id": f"kbval_{uuid.uuid4().hex[:12]}",
        "kind": kind,
        "dialect": dialect,
        "active_db": active_db,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "item_count": len(items),
        "issue_count": issue_count,
        "failed_count": failed_count,
        "warning_count": warning_count,
        "items": items,
    }

    settings = dict(tenant.settings or get_default_tenant_settings())
    records = list(settings.get("knowledge_validation_records") or [])
    records.insert(0, record)
    settings["knowledge_validation_records"] = records[:30]
    tenant.settings = settings
    db.commit()
    return record


def ensure_vn_instance(tenant_id: str, db: Session):
    """
    确保租户的 Vanna 实例处于就绪状态。

    该函数作为知识库操作的安全拦截器，负责：
    1. 如果实例已存在且连接有效，直接返回并刷新数据隔离条件
    2. 如果实例丢失（如后端重启、配置变更），从数据库恢复数据源连接
    3. 为新恢复的实例注入 CustomerId 隔离条件

    Args:
        tenant_id: 租户唯一标识
        db: 数据库会话

    Returns:
        CustomizedVanna: 就绪的租户专属 VN 实例
    """
    # 1. 缓存命中：实例健在且已知当前连接的数据源
    if tenant_id in app_state.vn_instances and app_state.active_db_names.get(tenant_id):
        vn_instance = app_state.vn_instances[tenant_id]
        # 刷新隔离条件（可能因配置变更而更新）
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        normalized_customer_id = resolve_tenant_customer_id(tenant)
        if normalized_customer_id:
            vn_instance.config['isolation_customer_id'] = normalized_customer_id
            vn_instance.isolation_customer_id = normalized_customer_id
            vn_instance.config['isolation_field_name'] = 'CustomerId'
            vn_instance.isolation_field_name = 'CustomerId'
        return vn_instance

    # 2. 缓存未命中：从数据库查出当前数据源并重新连接
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant or not tenant.settings:
        raise HTTPException(status_code=400, detail="未找到您的企业配置，请先连接数据源！")

    settings = tenant.settings
    default_source_id = settings.get("default_data_source_id")
    saved_sources = settings.get("saved_data_sources", [])

    source = next((s for s in saved_sources if s.get("id") == default_source_id), None)
    if not source:
        raise HTTPException(status_code=400, detail="未连接任何业务数据库，请先在界面连接！")

    # 重新连接数据库并创建 VN 实例
    _connect_with_source_config(source, tenant_id)
    vn_instance = app_state.vn_instances[tenant_id]

    # 注入数据隔离条件
    normalized_customer_id = resolve_tenant_customer_id(tenant)
    if normalized_customer_id:
        vn_instance.config['isolation_customer_id'] = normalized_customer_id
        vn_instance.isolation_customer_id = normalized_customer_id
        vn_instance.config['isolation_field_name'] = 'CustomerId'
        vn_instance.isolation_field_name = 'CustomerId'

    return vn_instance


@router.get("/api/training")
async def get_training_data(
    include_schema: bool = Query(False),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    获取当前租户的全部训练数据。

    默认过滤掉 DDL 类型的训练数据（表结构由系统自动管理），
    仅返回用户手动训练的问答对和业务规则文档。
    后台资产管理员可通过 include_schema=true 查看已写入 Vanna 的
    DDL 记忆，用于确认表结构训练是否成功。
    """
    tenant_id = current_user["tenant_id"]
    try:
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        tenant_settings = get_effective_tenant_settings(
            tenant.settings if tenant else None,
            get_platform_settings(db),
        )
        role_policies = tenant_settings.get("rbac_policies", {}).get(current_user.get("role", ""), [])
        can_view_schema_memory = (
            current_user.get("role") == "admin"
            or "manage_asset" in role_policies
        )
        if include_schema and not can_view_schema_memory:
            raise HTTPException(status_code=403, detail="无权查看表结构训练记忆")

        business_vn = get_business_kb_instance(tenant_id)
        global_business_vn = get_global_business_kb_instance()
        global_sql_vn = get_global_sql_kb_instance()
        records = []
        real_vn = None

        try:
            real_vn = ensure_vn_instance(tenant_id, db)
        except HTTPException:
            pass

        records.extend(_merge_training_rows(
            _training_records(global_business_vn, "documentation"),
            _training_records(business_vn, "documentation"),
        ))
        visible_global_sql = [
            row for row in _training_records(global_sql_vn, "sql")
            if _sql_metadata_visible(row.get("metadata") or {}, current_user)
        ]
        source_records = _training_records(real_vn) if real_vn is not None else []
        semantic_cards = {}
        if include_schema and tenant is not None:
            source_id = str((tenant.settings or {}).get("default_data_source_id") or "")
            semantic_cards = {
                item.table_name.lower(): item.card_json
                for item in db.query(TableSemanticCard).filter(
                    TableSemanticCard.tenant_id == tenant_id,
                    TableSemanticCard.data_source_id == source_id,
                ).all()
            }
        for row in _merge_training_rows(visible_global_sql, source_records):
            if row.get("training_data_type") == "ddl" and not include_schema:
                continue
            if row.get("training_data_type") == "documentation":
                continue
            if not include_schema and str(row.get("content", "")).strip().upper().startswith("CREATE"):
                continue
            if row.get("training_data_type") == "ddl":
                object_name = str(row.get("object_name") or "").lower()
                row = {**row, "semantic_card": semantic_cards.get(object_name)}
            records.append(row)

        return records
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/training")
def add_training(req: TrainRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    添加一条问答对训练数据到向量库。

    训练后 LLM 在生成 SQL 时会参考相似问题的历史 SQL 作为 Few-Shot 示例。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    effective_settings = get_effective_tenant_settings(
        tenant.settings if tenant else None,
        get_platform_settings(db),
    )
    role = current_user.get("role")
    role_policies = effective_settings.get("rbac_policies", {}).get(role, [])
    if role not in {"admin", "platform_admin"} and "train_kb_sql" not in role_policies:
        raise HTTPException(status_code=403, detail="无权录入标准 SQL 经验")
    scope = str(req.scope or "tenant").strip().lower()
    if scope not in {"tenant", "global"}:
        raise HTTPException(status_code=400, detail="标准 SQL 经验作用域必须是 tenant 或 global")
    if scope == "global" and current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="仅平台管理员可以录入全局标准 SQL 经验")
    global_sql_vn = get_global_sql_kb_instance()
    real_vn = None if scope == "global" else ensure_vn_instance(tenant_id, db)
    dialect = str(
        req.dialect
        or (real_vn.config.get("dialect") if real_vn is not None else "")
        or app_state.active_db_types.get(tenant_id)
        or "generic"
    ).lower()
    db_name = app_state.active_db_names.get(tenant_id, "") if scope == "tenant" else "*"
    data_source_id = str(effective_settings.get("default_data_source_id") or "") if scope == "tenant" else "*"
    referenced_tables = extract_sql_table_names(req.sql)
    ddl_docs = _load_ddl_docs_from_training_data(real_vn) if real_vn is not None else []
    fingerprint = schema_fingerprint(ddl_docs, referenced_tables)
    metadata = {
        "scope": scope,
        "tenant_id": tenant_id if scope == "tenant" else "*",
        "db_name": db_name,
        "data_source_id": data_source_id,
        "dialect": dialect,
        "schema_fingerprint": fingerprint,
        "schema_tables": ",".join(sorted(referenced_tables)),
        "review_status": "pending",
        "schema_version": fingerprint or "unknown",
    }
    item_id = upsert_sql_experience(global_sql_vn, req.question, req.sql, metadata)
    bump_rag_knowledge_revision()
    return {"status": "success", "id": item_id, "scope": scope}


@router.delete("/api/training/{train_id}")
def delete_training(train_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    删除指定 ID 的训练数据（问答对或业务规则）。
    """
    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    effective_settings = get_effective_tenant_settings(
        tenant.settings if tenant else None, get_platform_settings(db)
    )
    role = current_user.get("role")
    policies = effective_settings.get("rbac_policies", {}).get(role, [])
    business_vn = get_business_kb_instance(tenant_id)
    global_business_vn = get_global_business_kb_instance()
    global_sql_vn = get_global_sql_kb_instance()

    if _has_training_record(global_business_vn, train_id):
        if current_user.get("role") != "platform_admin":
            raise HTTPException(status_code=403, detail="仅平台管理员可以删除全局业务规则")
        result = global_business_vn.remove_training_data(id=train_id)
        if result is False:
            raise HTTPException(status_code=404, detail="训练数据不存在或已被删除")
        bump_rag_knowledge_revision()
        return {"status": "success"}

    if _has_training_record(business_vn, train_id):
        if role not in {"admin", "platform_admin"} and "train_kb_personal" not in policies:
            raise HTTPException(status_code=403, detail="无权删除企业业务规则")
        result = business_vn.remove_training_data(id=train_id)
        if result is False:
            raise HTTPException(status_code=404, detail="训练数据不存在或已被删除")
        bump_rag_knowledge_revision()
        return {"status": "success"}

    if _has_training_record(global_sql_vn, train_id):
        if role not in {"admin", "platform_admin"} and "train_kb_sql" not in policies:
            raise HTTPException(status_code=403, detail="无权删除标准 SQL 经验")
        metadata = get_sql_experience_metadata(global_sql_vn, train_id)
        if not _can_mutate_sql_metadata(metadata, current_user):
            raise HTTPException(status_code=403, detail="无权删除其他租户或平台的标准 SQL 经验")
        result = global_sql_vn.remove_training_data(id=train_id)
        if result is False:
            raise HTTPException(status_code=404, detail="训练数据不存在或已被删除")
        bump_rag_knowledge_revision()
        return {"status": "success"}

    try:
        real_vn = ensure_vn_instance(tenant_id, db)
    except HTTPException:
        raise

    if not _has_training_record(real_vn, train_id):
        raise HTTPException(status_code=404, detail="训练数据不存在")

    if role not in {"admin", "platform_admin"} and "train_kb_sql" not in policies:
        raise HTTPException(status_code=403, detail="无权删除训练数据")
    result = real_vn.remove_training_data(id=train_id)
    if result is False:
        raise HTTPException(status_code=404, detail="训练数据不存在或已被删除")
    bump_rag_knowledge_revision()
    return {"status": "success"}


@router.post("/api/knowledge/validate")
def validate_knowledge_base(req: KnowledgeValidationRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    管理员自动校验业务规则/术语和标准 SQL 经验库。

    校验会召回相关表结构，并调用当前租户默认大模型检查规则冲突、
    口径缺失、SQL 语法错误和数据源方言冲突。
    """
    if current_user.get("role") not in {"admin", "platform_admin"}:
        raise HTTPException(status_code=403, detail="仅管理员可以执行知识库自动校验")

    kind = (req.kind or "").strip().lower()
    if kind not in {"docs", "sqls"}:
        raise HTTPException(status_code=400, detail="校验类型必须是 docs 或 sqls")

    tenant_id = current_user["tenant_id"]
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在，请重新登录")

    try:
        real_vn = ensure_vn_instance(tenant_id, db)
    except HTTPException:
        if current_user.get("role") != "platform_admin":
            raise
        real_vn = None
    platform_settings = get_platform_settings(db)
    settings = get_effective_tenant_settings(tenant.settings if tenant else None, platform_settings)
    saved_llms = settings.get("saved_llms", [])
    default_id = settings.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm.get("id") == default_id), None) or (saved_llms[0] if saved_llms else None)
    if not target_llm:
        raise HTTPException(status_code=400, detail="未检测到默认大模型配置，请先在中央控制台添加模型")
    client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
    model = target_llm["model"]
    dialect = (
        (real_vn.config.get("dialect") if real_vn is not None else "")
        or app_state.active_db_types.get(tenant_id)
        or "generic"
    )

    try:
        if kind == "docs":
            rows = _merge_training_rows(
                _training_records(get_global_business_kb_instance(), "documentation"),
                _training_records(get_business_kb_instance(tenant_id), "documentation"),
            )
        else:
            global_rows = _training_records(get_global_sql_kb_instance(), "sql")
            if current_user.get("role") == "platform_admin":
                global_rows = [
                    {**row, "_sql_store": "global"} for row in global_rows
                    if str((row.get("metadata") or {}).get("scope") or "").lower() == "global"
                ]
                local_rows = []
            else:
                global_rows = [
                    {**row, "_sql_store": "global"} for row in global_rows
                    if _can_mutate_sql_metadata(row.get("metadata") or {}, current_user)
                ]
                local_rows = [
                    {**row, "_sql_store": "local"} for row in _training_records(real_vn, "sql")
                ]
            rows = _merge_training_rows(global_rows, local_rows)
        if not rows:
            return {"kind": kind, "dialect": dialect, "items": []}

        results = []
        for row in rows[:max(1, min(req.max_items or 50, 100))]:
            item_id = str(row.get("id", ""))
            if kind == "docs":
                clean_content = _clean_doc_prefix(str(row.get("content", "")))
                item = {"id": item_id, "content": clean_content}
                query_text = clean_content
                item_sql = ""
            else:
                item_sql = str(row.get("content", ""))
                item = {"id": item_id, "question": str(row.get("question", "")), "sql": item_sql}
                query_text = f"{item.get('question', '')}\n{item_sql}"

            related_ddl = _related_ddl_for_item(real_vn, query_text, item_sql) if real_vn is not None else []
            local_findings = _local_sql_findings(item_sql, dialect) if kind == "sqls" else []
            validation = _call_validation_llm(
                client=client,
                model=model,
                kind=kind,
                item=item,
                dialect=dialect,
                related_ddl=related_ddl,
                local_findings=local_findings,
            )

            if kind == "sqls" and item_id:
                review_status = {
                    "pass": "approved",
                    "warning": "pending",
                    "fail": "rejected",
                }.get(str(validation.get("status") or "").lower(), "pending")
                target_vn = get_global_sql_kb_instance() if row.get("_sql_store") == "global" else real_vn
                existing_metadata = get_sql_experience_metadata(target_vn, item_id)
                referenced_tables = extract_sql_table_names(item_sql)
                ddl_docs = _load_ddl_docs_from_training_data(real_vn) if real_vn is not None else []
                current_fingerprint = schema_fingerprint(ddl_docs, referenced_tables)
                set_sql_experience_metadata(target_vn, item_id, {
                    "scope": existing_metadata.get("scope") or "tenant",
                    "tenant_id": existing_metadata.get("tenant_id") or tenant_id,
                    "db_name": existing_metadata.get("db_name") or app_state.active_db_names.get(tenant_id, ""),
                    "data_source_id": existing_metadata.get("data_source_id") or settings.get("default_data_source_id") or "*",
                    "dialect": existing_metadata.get("dialect") or str(dialect).lower(),
                    "schema_fingerprint": current_fingerprint or existing_metadata.get("schema_fingerprint") or "",
                    "schema_tables": ",".join(sorted(referenced_tables)),
                    "schema_version": current_fingerprint or "unknown",
                    "review_status": review_status,
                    "validated_at": datetime.utcnow().isoformat() + "Z",
                })

            results.append({
                **item,
                "status": validation["status"],
                "summary": validation["summary"],
                "related_assets": validation["related_assets"],
                "issues": validation["issues"],
                "related_ddl_count": len(related_ddl),
            })

        if kind == "sqls" and results:
            bump_rag_knowledge_revision()
        record = _save_validation_record(
            db=db,
            tenant=tenant,
            kind=kind,
            dialect=dialect,
            items=results,
            active_db=app_state.active_db_names.get(tenant_id, ""),
        )
        return {
            "record_id": record["record_id"],
            "created_at": record["created_at"],
            "kind": kind,
            "dialect": dialect,
            "active_db": record["active_db"],
            "items": results,
            "issue_count": record["issue_count"],
            "failed_count": record["failed_count"],
            "warning_count": record["warning_count"],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"知识库校验失败: {str(e)}")


@router.get("/api/knowledge/validation_records")
def get_knowledge_validation_records(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """获取当前租户的知识库校验历史记录摘要。"""
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可以查看知识库校验记录")

    tenant = db.query(Tenant).filter(Tenant.id == current_user["tenant_id"]).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在，请重新登录")

    records = list((tenant.settings or {}).get("knowledge_validation_records") or [])
    summaries = []
    for record in records:
        summaries.append({
            "record_id": record.get("record_id"),
            "kind": record.get("kind"),
            "dialect": record.get("dialect"),
            "active_db": record.get("active_db"),
            "created_at": record.get("created_at"),
            "item_count": record.get("item_count", len(record.get("items") or [])),
            "issue_count": record.get("issue_count", 0),
            "failed_count": record.get("failed_count", 0),
            "warning_count": record.get("warning_count", 0),
        })
    return {"records": summaries}


@router.get("/api/knowledge/validation_records/{record_id}")
def get_knowledge_validation_record(record_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """获取单条知识库校验历史记录明细。"""
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可以查看知识库校验记录")

    tenant = db.query(Tenant).filter(Tenant.id == current_user["tenant_id"]).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在，请重新登录")

    records = list((tenant.settings or {}).get("knowledge_validation_records") or [])
    record = next((item for item in records if item.get("record_id") == record_id), None)
    if not record:
        raise HTTPException(status_code=404, detail="校验记录不存在")
    return record


@router.post("/api/train_doc")
async def train_business_rule(req: DocRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    录入一条业务规则文档到向量库。

    支持两种作用域：
    - global: 全局规则，本租户所有用户可见，以 [GLOBAL] 前缀标记
    - tenant: 企业规则，本租户所有用户可见，以 [TENANT:tenant_id] 前缀标记

    规则内容会被向量化并存入 ChromaDB 的 documentation 集合，
    在 SQL 生成时通过混合检索（向量 + 关键词）召回匹配的规则。
    """
    tenant_id = current_user["tenant_id"]
    if not req.content or not req.content.strip():
        raise HTTPException(status_code=400, detail="规则内容不能为空")
    try:
        # 按作用域添加前缀标记，用于后续检索时的权限过滤
        scope = (req.scope or "global").lower()
        if scope not in {"tenant", "personal", "global"}:
            raise HTTPException(status_code=400, detail="业务规则作用域无效")
        if scope == "global" and current_user.get("role") != "platform_admin":
            raise HTTPException(status_code=403, detail="仅平台管理员可以录入全局业务规则")
        prefix = f"[TENANT:{tenant_id}]" if scope in ("tenant", "personal") else "[GLOBAL]"
        final_text = f"{prefix} {req.content.strip()}"

        business_vn = get_global_business_kb_instance() if scope not in ("tenant", "personal") else get_business_kb_instance(tenant_id)
        business_vn.train(documentation=final_text)
        bump_rag_knowledge_revision()
        scope_label = "企业" if scope in ("tenant", "personal") else "全局"
        return {"status": "success", "message": f"成功将{scope_label}业务规则录入 AI 大脑"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"录入失败: {str(e)}")


@router.get("/api/search_kb")
async def search_knowledge_base(q: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    搜索知识库中的问答对（SQL 类型训练数据）。

    基于语义相似度检索与查询最相关的历史问答对，
    返回其 question 和 sql 内容供前端展示和参考。
    """
    tenant_id = current_user["tenant_id"]
    if not q or not q.strip():
        return {"data": []}
    try:
        real_vn = ensure_vn_instance(tenant_id, db)
        global_sql_vn = get_global_sql_kb_instance()
        local_rows = _training_records(real_vn, "sql")
        global_rows = [
            {**row, "store_scope": "global"} for row in _training_records(global_sql_vn, "sql")
            if _sql_metadata_visible(row.get("metadata") or {}, current_user)
        ]
        local_rows = [{**row, "store_scope": "local"} for row in local_rows]
        training_rows = _merge_training_rows(global_rows, local_rows)
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        settings = get_effective_tenant_settings(tenant.settings if tenant else None, get_platform_settings(db))
        dialect = str(real_vn.config.get("dialect") or app_state.active_db_types.get(tenant_id) or "generic").lower()
        data_source_id = str(settings.get("default_data_source_id") or "")
        ddl_docs = _load_ddl_docs_from_training_data(real_vn)
        similar_sqls = merge_sql_search_items(
            retrieve_similar_question_sql(
                global_sql_vn, q, store_scope="global", tenant_id=tenant_id,
                data_source_id=data_source_id, dialect=dialect,
            ),
            retrieve_similar_question_sql(real_vn, q, store_scope="local"),
        )
        similar_sqls = filter_sql_items_by_applicability(
            similar_sqls, tenant_id=tenant_id,
            db_name=app_state.active_db_names.get(tenant_id, ""), dialect=dialect,
            current_schema_fingerprint=schema_fingerprint(ddl_docs),
            data_source_id=data_source_id, current_ddl=ddl_docs,
        )
        sql_keyword_corpus = build_sql_search_corpus(training_rows)
        similar_sqls = merge_sql_search_items(similar_sqls, sql_keyword_corpus)
        similar_sqls = filter_sql_items_by_applicability(
            similar_sqls, tenant_id=tenant_id,
            db_name=app_state.active_db_names.get(tenant_id, ""), dialect=dialect,
            current_schema_fingerprint=schema_fingerprint(ddl_docs),
            data_source_id=data_source_id, current_ddl=ddl_docs,
        )
        similar_sqls = filter_sql_items_by_relevance(q, similar_sqls)
        results = []
        for i, item in enumerate(similar_sqls):
            question = item.get("question", "")
            sql = item.get("sql", "")
            item_id = item.get("id") or _find_training_row_id(training_rows, "sql", question=question, content=sql) or f"search_{i}"
            results.append({
                "id": item_id,
                "question": question,
                "content": sql,
                "training_data_type": "sql"
            })
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/search_doc")
async def search_knowledge_documentation(q: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    业务规则与术语（Documentation）专属语义检索接口。

    与 search_kb 的区别：此接口仅检索 documentation 集合，
    用于查找匹配的业务术语定义和业务规则，而非 SQL 示例。
    """
    tenant_id = current_user["tenant_id"]
    if not q or not q.strip():
        return {"status": "success", "data": []}

    try:
        business_vn = get_business_kb_instance(tenant_id)
        global_business_vn = get_global_business_kb_instance()

        # 调用共享业务知识库的 documentation 专用检索方法，并按企业作用域过滤结果
        similar_docs = []
        similar_docs.extend(global_business_vn.get_related_documentation(question=q) or [])
        similar_docs.extend(business_vn.get_related_documentation(question=q) or [])
        similar_docs = _filter_rule_docs_by_scope(
            similar_docs,
            current_user.get("username", ""),
            tenant_id,
        )
        similar_docs = filter_rule_docs_by_relevance(q, similar_docs)
        training_rows = _merge_training_rows(
            _training_records(global_business_vn, "documentation"),
            _training_records(business_vn, "documentation"),
        )

        # 将纯文本字符串列表包装为前端 Table 可渲染的统一格式
        results = []
        for i, doc in enumerate(similar_docs):
            item_id = _find_training_row_id(training_rows, "documentation", content=doc) or f"search_doc_{i}"
            results.append({
                "id": item_id,
                "content": doc,
                "training_data_type": "documentation"
            })

        return {"status": "success", "data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"业务规则检索失败: {str(e)}")
