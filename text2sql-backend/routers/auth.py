from datetime import datetime
from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from schemas.payloads import LoginRequest, RoleUpdateRequest, AddUserRequest, CreateTenantRequest, UpdateTenantRequest
from core.security import create_access_token, get_current_user

# 引入数据库核心引擎与实体模型
from core.db import get_db
from core.models import User, Tenant, ChatSession, Dashboard

router = APIRouter()


def _tenant_deleted_meta(tenant: Tenant):
    settings = tenant.settings if tenant and tenant.settings else {}
    is_deleted = bool(settings.get("is_deleted", False))
    deleted_at = settings.get("deleted_at")
    return is_deleted, deleted_at


@router.post("/api/login")
async def system_login(req: LoginRequest, db: Session = Depends(get_db)):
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
    tenant_id = current_user["tenant_id"]
    # 只查询属于当前企业的用户
    users = db.query(User).filter(User.tenant_id == tenant_id).all()
    return [{"username": u.username, "role": u.role} for u in users]


@router.put("/api/users/{username}/role")
async def update_user_role(username: str, req: RoleUpdateRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    
    # 【改进】同时过滤 tenant_id 和 username（因为主键现在是复合的）
    target_user = db.query(User).filter(
        User.username == username,
        User.tenant_id == tenant_id
    ).first()
    
    if not target_user:
        raise HTTPException(status_code=404, detail="用户不存在或无权修改")
        
    if username == "admin" and req.role != "admin":
        raise HTTPException(status_code=403, detail="无法降级初始超级管理员")
        
    target_user.role = req.role
    db.commit() # 提交到数据库
    
    return {"status": "success", "message": f"成功将 {username} 的权限修改为 {req.role}"}


@router.post("/api/users")
async def add_system_user(req: AddUserRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    real_tenant_id = current_user["tenant_id"] 
    
    # 【改进】只检查当前企业内是否存在该用户名，而不是全局检查
    # 这样不同企业可以拥有相同的用户名
    existing_user = db.query(User).filter(
        User.username == req.username,
        User.tenant_id == real_tenant_id
    ).first()
    
    if existing_user:
        raise HTTPException(
            status_code=400, 
            detail=f"账号名 [{req.username}] 在本企业内已存在。请使用其他账号名。"
        )
        
    # 创建新用户并写入数据库
    new_user = User(
        username=req.username,
        password_hash=req.password,
        role=req.role,
        tenant_id=real_tenant_id
    )
    db.add(new_user)
    db.commit() # 落地到硬盘
    
    return {"status": "success", "message": f"欢迎新成员！用户 {req.username} 已成功入库"}

# ===================================================================
# SaaS 平台运营 API (仅限 platform_admin 角色调用)
# ===================================================================

@router.get("/api/platform/tenants")
async def get_all_tenants(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    tenants = db.query(Tenant).filter(Tenant.id != "SYSTEM").all()
    tenant_list = []
    
    for t in tenants:
        users = db.query(User).filter(User.tenant_id == t.id).all()
        root_user = next((u.username for u in users if u.role == "admin"), "无")
        llm_configured = len(t.settings.get("saved_llms", [])) > 0 if t.settings else False
        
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

@router.post("/api/platform/create_tenant")
async def create_new_tenant(req: CreateTenantRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")
        
    if db.query(Tenant).filter(Tenant.id == req.new_tenant_id).first():
        raise HTTPException(status_code=400, detail="该企业标识已存在，请换一个")
    
    from core.config import get_default_tenant_settings
    
    # 1. 创建租户实体
    new_tenant = Tenant(
        id=req.new_tenant_id,
        customer_id=req.new_tenant_id,
        settings=get_default_tenant_settings()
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
    
    db.commit() # 强一致性提交事务
        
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