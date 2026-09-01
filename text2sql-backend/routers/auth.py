"""
认证与用户管理路由模块。

提供登录鉴权、用户 CRUD、租户管理（平台管理员）等核心认证功能。
所有非平台级接口均自动绑定当前用户的 tenant_id，确保租户隔离。
"""

from datetime import datetime
from fastapi import APIRouter, HTTPException, Depends, Query, Body
from sqlalchemy.orm import Session
from schemas.payloads import LoginRequest, RoleUpdateRequest, AddUserRequest, CreateTenantRequest, UpdateTenantRequest
from core.security import create_access_token, get_current_user

from core.db import get_db
from core.models import User, Tenant, ChatSession, Dashboard
from core.state import app_state
from services.rag_retriever import load_training_records_from_collections
from core.config import get_default_tenant_settings, get_effective_tenant_settings, get_platform_settings

router = APIRouter()


def _tenant_effective_settings(db: Session, tenant: Tenant | None) -> dict:
    return get_effective_tenant_settings(tenant.settings if tenant else None, get_platform_settings(db))


def _tenant_deleted_meta(tenant: Tenant):
    """
    读取租户的软删除状态元数据。

    从 Tenant.settings JSON 字段中提取 is_deleted 和 deleted_at 标记，
    用于登录拦截和管理界面展示。

    Args:
        tenant: 租户 ORM 实例

    Returns:
        tuple[bool, str|None]: (是否已删除, 删除时间 ISO 字符串)
    """
    settings = tenant.settings if tenant and tenant.settings else {}
    is_deleted = bool(settings.get("is_deleted", False))
    deleted_at = settings.get("deleted_at")
    return is_deleted, deleted_at


def _count_training_records(records):
    counts = {"sql": 0, "ddl": 0, "documentation": 0, "errors": 0}
    for item in records:
        item_type = item.get("training_data_type")
        if item_type in counts:
            counts[item_type] += 1
        if item.get("training_data_error"):
            counts["errors"] += 1
    return counts


@router.post("/api/login")
async def system_login(req: LoginRequest, db: Session = Depends(get_db)):
    """
    系统登录接口。

    鉴权逻辑：
    - 平台管理员 (xiaofeng_admin) 统一按 SYSTEM 租户鉴权
    - 普通租户用户通过 tenant_id + username 精确定位，避免跨企业同名歧义
    - 已停用企业（软删除）的用户禁止登录

    Returns:
        dict: 含 access_token、username、role、tenant_id 的登录响应
    """
    # 平台管理员账号允许填写或留空 tenant_id，统一按 SYSTEM 租户鉴权
    if req.username == "xiaofeng_admin":
        user = db.query(User).filter(
            User.username == req.username,
            User.role == "platform_admin",
            User.tenant_id == "SYSTEM"
        ).first()
    else:
        if not req.tenant_id:
            raise HTTPException(status_code=400, detail="请填写企业标识")

        # 使用 tenant_id + username 精确定位账号，避免跨企业同名同密歧义
        user = db.query(User).filter(
            User.tenant_id == req.tenant_id,
            User.username == req.username
        ).first()

    if not user or user.password_hash != req.password:
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    # 普通租户账号：若企业已停用，禁止登录
    if user.role != "platform_admin":
        tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
        is_deleted, _ = _tenant_deleted_meta(tenant)
        if is_deleted:
            raise HTTPException(status_code=403, detail="该企业已被停用，请联系平台管理员恢复后再登录")

    # 签发 JWT 令牌
    token_data = {"username": user.username, "role": user.role, "tenant_id": user.tenant_id}
    access_token = create_access_token(token_data)

    return {
        "status": "success",
        "username": user.username,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "access_token": access_token
    }


@router.get("/api/users")
async def get_system_users(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前租户的所有用户列表。

    自动从 JWT Token 提取 tenant_id，仅返回本企业范围内的用户。
    """
    tenant_id = current_user["tenant_id"]
    users = db.query(User).filter(User.tenant_id == tenant_id).all()
    return [{"username": u.username, "role": u.role} for u in users]


@router.put("/api/users/{username}/role")
async def update_user_role(username: str, req: RoleUpdateRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    修改指定用户的角色。

    使用复合主键 (tenant_id, username) 精确定位目标用户。
    禁止降级初始超级管理员 (admin)。
    """
    tenant_id = current_user["tenant_id"]

    # 同时过滤 tenant_id 和 username（复合主键定位）
    target_user = db.query(User).filter(
        User.username == username,
        User.tenant_id == tenant_id
    ).first()

    if not target_user:
        raise HTTPException(status_code=404, detail="用户不存在或无权修改")

    # 保护初始 admin 账号不被降级
    if username == "admin" and req.role != "admin":
        raise HTTPException(status_code=403, detail="无法降级初始超级管理员")

    target_user.role = req.role
    db.commit()

    return {"status": "success", "message": f"成功将 {username} 的权限修改为 {req.role}"}


@router.post("/api/users")
async def add_system_user(req: AddUserRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    向当前租户添加新用户。

    用户名仅需在本租户内唯一，不同租户可使用相同用户名。
    """
    real_tenant_id = current_user["tenant_id"]

    # 只检查当前企业内是否存在该用户名（而非全局检查）
    existing_user = db.query(User).filter(
        User.username == req.username,
        User.tenant_id == real_tenant_id
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=400,
            detail=f"账号名 [{req.username}] 在本企业内已存在。请使用其他账号名。"
        )

    new_user = User(
        username=req.username,
        password_hash=req.password,
        role=req.role,
        tenant_id=real_tenant_id
    )
    db.add(new_user)
    db.commit()

    return {"status": "success", "message": f"欢迎新成员！用户 {req.username} 已成功入库"}


# ===================================================================
# SaaS 平台运营 API (仅限 platform_admin 角色调用)


@router.get("/api/platform/shared-resources")
async def get_platform_shared_resources(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return the authoritative SYSTEM settings and shared knowledge records."""
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="仅平台超级管理员可以查看平台共享资源")
    platform_tenant = db.query(Tenant).filter(Tenant.id == "SYSTEM").first()
    if not platform_tenant:
        raise HTTPException(status_code=404, detail="平台租户不存在")

    records = []
    records.extend(load_training_records_from_collections(app_state.get_global_business_kb_vn(), "documentation"))
    records.extend(load_training_records_from_collections(app_state.get_global_sql_vn(), "sql"))
    return {
        "status": "success",
        "settings": platform_tenant.settings or {},
        "data": records,
        "counts": _count_training_records(records),
    }
# ===================================================================


@router.get("/api/platform/tenants")
async def get_all_tenants(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取所有租户列表（平台管理员专属）。

    返回每个租户的用户数、管理员账号、LLM 配置状态及软删除状态。
    """
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    tenants = db.query(Tenant).filter(Tenant.id != "SYSTEM").all()
    tenant_list = []

    for t in tenants:
        users = db.query(User).filter(User.tenant_id == t.id).all()
        root_user = next((u.username for u in users if u.role == "admin"), "无")
        llm_configured = len(_tenant_effective_settings(db, t).get("saved_llms", [])) > 0

        is_deleted, deleted_at = _tenant_deleted_meta(t)

        tenant_list.append({
            "tenant_id": t.id,
            "name": t.name,
            "user_count": len(users),
            "root_user": root_user,
            "llm_configured": llm_configured,
            "is_deleted": is_deleted,
            "deleted_at": deleted_at
        })

    return {"status": "success", "data": tenant_list}


@router.get("/api/platform/tenants/{tenant_id}/training")
async def get_tenant_training_snapshot(
    tenant_id: str,
    include_schema: bool = Query(True),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    查看指定租户已写入 Vanna 的训练记忆（平台管理员专属）。

    该接口只读展示业务知识、SQL 经验和表结构 DDL，用于后台确认
    训练是否真实落入对应 collection。
    """
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    if tenant_id == "SYSTEM":
        raise HTTPException(status_code=400, detail="系统租户没有业务训练记忆")

    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="企业不存在")

    real_vn = None
    source_status = "ready"
    source_error = None
    try:
        from routers.knowledge import ensure_vn_instance

        real_vn = ensure_vn_instance(tenant_id, db)
    except Exception as exc:
        source_status = "unavailable"
        source_error = str(exc)[:300]

    records = []
    business_vn = app_state.get_business_kb_vn(tenant_id)
    global_business_vn = app_state.get_global_business_kb_vn()
    global_sql_vn = app_state.get_global_sql_vn()
    records.extend(load_training_records_from_collections(global_business_vn, "documentation"))
    records.extend(load_training_records_from_collections(business_vn, "documentation"))
    records.extend(load_training_records_from_collections(global_sql_vn, "sql"))

    if real_vn is not None:
        for row in load_training_records_from_collections(real_vn):
            if row.get("training_data_type") == "documentation":
                continue
            if row.get("training_data_type") == "ddl" and not include_schema:
                continue
            records.append(row)

    return {
        "status": "success",
        "tenant_id": tenant_id,
        "source_status": source_status,
        "source_error": source_error,
        "counts": _count_training_records(records),
        "data": records,
    }


@router.post("/api/platform/shared-resources/bootstrap")
async def bootstrap_platform_shared_resources(
    source_tenant_id: str = Body(..., embed=True),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Migrate legacy shared resources from an existing tenant into SYSTEM."""
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="仅平台超级管理员可以初始化平台共享资源")
    if source_tenant_id == "SYSTEM":
        raise HTTPException(status_code=400, detail="不能将 SYSTEM 作为迁移源")

    source_tenant = db.query(Tenant).filter(Tenant.id == source_tenant_id).first()
    platform_tenant = db.query(Tenant).filter(Tenant.id == "SYSTEM").first()
    if not source_tenant or not platform_tenant:
        raise HTTPException(status_code=404, detail="迁移源企业或平台租户不存在")

    from routers.knowledge import ensure_vn_instance

    source_vn = ensure_vn_instance(source_tenant_id, db)
    source_business_vn = app_state.get_business_kb_vn(source_tenant_id)
    platform_business_vn = app_state.get_global_business_kb_vn()
    platform_sql_vn = app_state.get_global_sql_vn()

    platform_settings = dict(platform_tenant.settings or {})
    source_settings = source_tenant.settings or {}
    llm_imported = 0
    if not platform_settings.get("saved_llms") and source_settings.get("saved_llms"):
        platform_settings["saved_llms"] = source_settings["saved_llms"]
        platform_settings["default_llm_id"] = source_settings.get("default_llm_id", "")
        platform_settings["planner_llm_id"] = source_settings.get("planner_llm_id", "")
        platform_settings["preview_semantic_llm_id"] = source_settings.get("preview_semantic_llm_id", "")
        llm_imported = len(platform_settings["saved_llms"])

    doc_count = 0
    for row in load_training_records_from_collections(source_business_vn, "documentation"):
        content = str(row.get("content") or "").strip()
        if not content.upper().startswith("[GLOBAL]"):
            continue
        platform_business_vn.train(documentation=content)
        doc_count += 1

    sql_count = 0
    for row in load_training_records_from_collections(source_vn, "sql"):
        question = str(row.get("question") or "").strip()
        sql = str(row.get("content") or row.get("sql") or "").strip()
        if question and sql:
            platform_sql_vn.train(question=question, sql=sql)
            sql_count += 1

    platform_tenant.settings = platform_settings
    db.commit()
    return {"status": "success", "llm_imported": llm_imported, "documentation_imported": doc_count, "sql_imported": sql_count}


@router.post("/api/platform/create_tenant")
async def create_new_tenant(req: CreateTenantRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    创建新租户（平台管理员专属）。

    同步创建租户实体及其超级管理员账号，配置默认的 LLM 和 RBAC 设置。
    """
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    if db.query(Tenant).filter(Tenant.id == req.new_tenant_id).first():
        raise HTTPException(status_code=400, detail="该企业标识已存在，请换一个")

    # 1. 创建租户实体
    default_settings = get_default_tenant_settings()
    default_settings["saved_llms"] = []
    default_settings["default_llm_id"] = ""
    default_settings["planner_llm_id"] = ""
    default_settings["preview_semantic_llm_id"] = ""
    new_tenant = Tenant(
        id=req.new_tenant_id,
        customer_id=req.new_tenant_id,
        settings=default_settings
    )
    db.add(new_tenant)

    # 2. 创建该租户的超级管理员
    new_root_user = User(
        username=req.root_username,
        password_hash=req.root_password,
        role="admin",
        tenant_id=req.new_tenant_id
    )
    db.add(new_root_user)

    db.commit()

    return {
        "status": "success",
        "message": f"企业 [{req.new_tenant_id}] 已成功开通！"
    }


@router.put("/api/platform/tenants/{tenant_id}")
async def update_tenant(
    tenant_id: str,
    req: UpdateTenantRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    更新租户信息（平台管理员专属）。

    支持修改企业名称、管理员用户名和密码。
    管理员用户名变更时自动同步更新 ChatSession 和 Dashboard 中的引用。
    """
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    if tenant_id == "SYSTEM":
        raise HTTPException(status_code=400, detail="系统租户不允许修改")

    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="企业不存在")

    if req.name is not None:
        tenant.name = req.name.strip() if req.name else None

    if req.root_username:
        target_username = req.root_username.strip()
        root_user = db.query(User).filter(
            User.tenant_id == tenant_id,
            User.role == "admin"
        ).first()

        if not root_user:
            raise HTTPException(status_code=404, detail="该企业未找到管理员账号")

        # 检查新用户名是否已存在
        duplicated = db.query(User).filter(
            User.tenant_id == tenant_id,
            User.username == target_username
        ).first()
        if duplicated and duplicated.username != root_user.username:
            raise HTTPException(status_code=400, detail="该企业内已存在同名账号")

        old_username = root_user.username
        if old_username != target_username:
            # 同步更新相关业务表中的用户名引用
            db.query(ChatSession).filter(
                ChatSession.tenant_id == tenant_id,
                ChatSession.username == old_username
            ).update({"username": target_username}, synchronize_session=False)

            db.query(Dashboard).filter(
                Dashboard.tenant_id == tenant_id,
                Dashboard.username == old_username
            ).update({"username": target_username}, synchronize_session=False)

            root_user.username = target_username

        if req.root_password:
            root_user.password_hash = req.root_password
    else:
        if req.root_password:
            root_user = db.query(User).filter(
                User.tenant_id == tenant_id,
                User.role == "admin"
            ).first()
            if not root_user:
                raise HTTPException(status_code=404, detail="该企业未找到管理员账号")
            root_user.password_hash = req.root_password

    db.commit()
    return {"status": "success", "message": f"企业 [{tenant_id}] 信息更新成功"}


@router.delete("/api/platform/tenants/{tenant_id}")
async def delete_tenant(
    tenant_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    停用租户（软删除，平台管理员专属）。

    通过设置 Tenant.settings 中的 is_deleted 标记实现软删除，
    保留数据以便后续恢复。
    """
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    if tenant_id == "SYSTEM":
        raise HTTPException(status_code=400, detail="系统租户不允许停用")

    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="企业不存在")

    settings = dict(tenant.settings or {})
    if settings.get("is_deleted"):
        return {"status": "success", "message": f"企业 [{tenant_id}] 已是停用状态"}

    settings["is_deleted"] = True
    settings["deleted_at"] = datetime.utcnow().isoformat()
    tenant.settings = settings
    db.commit()

    return {"status": "success", "message": f"企业 [{tenant_id}] 已停用（软删除）"}


@router.post("/api/platform/tenants/{tenant_id}/restore")
async def restore_tenant(
    tenant_id: str,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    恢复已停用的租户（平台管理员专属）。

    清除 is_deleted 标记和 deleted_at 时间戳，使租户恢复可用状态。
    """
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="企业不存在")

    settings = dict(tenant.settings or {})
    settings["is_deleted"] = False
    settings["deleted_at"] = None
    tenant.settings = settings
    db.commit()

    return {"status": "success", "message": f"企业 [{tenant_id}] 已恢复"}
