from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from schemas.payloads import LoginRequest, RoleUpdateRequest, AddUserRequest, CreateTenantRequest
from core.security import create_access_token, get_current_user

# 引入数据库核心引擎与实体模型
from core.db import get_db
from core.models import User, Tenant

router = APIRouter()

@router.post("/api/login")
async def system_login(req: LoginRequest, db: Session = Depends(get_db)):
    # 1. 查库：核对账号密码
    user = db.query(User).filter(User.username == req.username).first()
    if not user or user.password_hash != req.password:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    
    # 2. 签发 JWT 令牌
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
    
    target_user = db.query(User).filter(User.username == username).first()
    
    if not target_user or target_user.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="用户不存在或无权修改")
        
    if username == "admin" and req.role != "admin":
        raise HTTPException(status_code=403, detail="无法降级初始超级管理员")
        
    target_user.role = req.role
    db.commit() # 提交到数据库
    
    return {"status": "success", "message": f"成功将 {username} 的权限修改为 {req.role}"}


@router.post("/api/users")
async def add_system_user(req: AddUserRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    real_tenant_id = current_user["tenant_id"] 
    
    existing_user = db.query(User).filter(User.username == req.username).first()
    if existing_user:
        raise HTTPException(
            status_code=400, 
            detail=f"账号名 [{req.username}] 已在平台中被占用。为保证跨企业登录安全，请使用【企业邮箱】或带企业前缀的名称作为账号！"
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
        
        tenant_list.append({
            "tenant_id": t.id,
            "user_count": len(users),
            "root_user": root_user,
            "llm_configured": llm_configured
        })
        
    return {"status": "success", "data": tenant_list}

@router.post("/api/platform/create_tenant")
async def create_new_tenant(req: CreateTenantRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")
        
    if db.query(User).filter(User.username == req.root_username).first():
        raise HTTPException(status_code=400, detail="该初始账号已被占用，请换一个")
        
    if db.query(Tenant).filter(Tenant.id == req.new_tenant_id).first():
        raise HTTPException(status_code=400, detail="该企业标识已存在，请换一个")
    
    from core.config import get_default_tenant_settings
    
    # 1. 创建租户实体
    new_tenant = Tenant(
        id=req.new_tenant_id,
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