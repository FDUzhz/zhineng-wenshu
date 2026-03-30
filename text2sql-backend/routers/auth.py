from fastapi import APIRouter, HTTPException, Depends
from schemas.payloads import LoginRequest, RoleUpdateRequest, AddUserRequest, CreateTenantRequest
from core.config import SYSTEM_USERS_TABLE
from core.security import create_access_token, get_current_user

router = APIRouter()

@router.post("/api/login")
async def system_login(req: LoginRequest):
    user = SYSTEM_USERS_TABLE.get(req.username)
    if not user or user["password"] != req.password:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    
    tenant_id = user.get("tenant_id", "default_tenant")
    
    # 将企业标识和身份打包，用私钥签发 JWT 令牌
    token_data = {"username": req.username, "role": user["role"], "tenant_id": tenant_id}
    access_token = create_access_token(token_data)
    
    return {
        "status": "success",
        "username": req.username,
        "role": user["role"],
        "tenant_id": tenant_id,
        "access_token": access_token  # 将这把不可篡改的密钥发给前端
    }


@router.get("/api/users")
async def get_system_users(current_user: dict = Depends(get_current_user)):
    # 逻辑隔离：只返回属于当前企业 ID 的用户
    tenant_id = current_user["tenant_id"]
    return [
        {"username": k, "role": v["role"]}
        for k, v in SYSTEM_USERS_TABLE.items()
        if v.get("tenant_id") == tenant_id
    ]


# 挂载 JWT 拦截器，并校验被修改用户是否属于当前企业
@router.put("/api/users/{username}/role")
async def update_user_role(username: str, req: RoleUpdateRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    
    target_user = SYSTEM_USERS_TABLE.get(username)
    # 越权拦截：如果目标用户不存在，或者目标用户不属于当前操作者的企业，直接拒绝！
    if not target_user or target_user.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="用户不存在或无权修改")
        
    if username == "admin" and req.role != "admin":
        raise HTTPException(status_code=403, detail="无法降级初始超级管理员")
        
    SYSTEM_USERS_TABLE[username]["role"] = req.role
    return {"status": "success", "message": f"成功将 {username} 的权限修改为 {req.role}"}


# 挂载 JWT 拦截器，强制使用服务端解析出的 tenant_id
@router.post("/api/users")
async def add_system_user(req: AddUserRequest, current_user: dict = Depends(get_current_user)):
    real_tenant_id = current_user["tenant_id"] 
    
    # 优化商业级 SaaS 的防重名拦截提示
    if req.username in SYSTEM_USERS_TABLE:
        raise HTTPException(
            status_code=400, 
            detail=f"账号名 [{req.username}] 已在平台中被占用。为保证跨企业登录安全，请使用【企业邮箱】（如 {req.username}@company.com）或带企业前缀的名称作为账号！"
        )
        
    # 创建用户时，强制打上服务端绝对可信的企业烙印
    SYSTEM_USERS_TABLE[req.username] = {
        "password": req.password,
        "role": req.role,
        "tenant_id": real_tenant_id
    }
    return {"status": "success", "message": f"欢迎新成员！用户 {req.username} 已成功入库"}


# ===================================================================
# SaaS 平台运营 API (仅限 platform_admin 角色调用)
# ===================================================================

@router.get("/api/platform/tenants")
async def get_all_tenants(current_user: dict = Depends(get_current_user)):
    # 非平台管理员，直接物理阻断！
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")

    from core.config import SYSTEM_SETTINGS_TABLE
    
    tenant_list = []
    # 遍历内存中所有的企业配置池（未来可以换成 SELECT * FROM tenants 表）
    for t_id, settings in SYSTEM_SETTINGS_TABLE.items():
        # 统计该租户下的总用户数
        users = [k for k, v in SYSTEM_USERS_TABLE.items() if v.get("tenant_id") == t_id]
        # 找出该租户的超管账号
        root_user = next((k for k, v in SYSTEM_USERS_TABLE.items() if v.get("tenant_id") == t_id and v.get("role") == "admin"), "无")
        
        tenant_list.append({
            "tenant_id": t_id,
            "user_count": len(users),
            "root_user": root_user,
            "llm_configured": len(settings.get("saved_llms", [])) > 0
        })
        
    return {"status": "success", "data": tenant_list}


@router.post("/api/platform/create_tenant")
async def create_new_tenant(req: CreateTenantRequest, current_user: dict = Depends(get_current_user)):
    # 拦截
    if current_user.get("role") != "platform_admin":
        raise HTTPException(status_code=403, detail="越权访问：该接口仅限平台超级管理员调用")
        
    if req.root_username in SYSTEM_USERS_TABLE:
        raise HTTPException(status_code=400, detail="该初始账号已被占用，请换一个")
        
    SYSTEM_USERS_TABLE[req.root_username] = {
        "password": req.root_password,
        "role": "admin", 
        "tenant_id": req.new_tenant_id
    }
    
    from core.config import SYSTEM_SETTINGS_TABLE, get_default_tenant_settings
    if req.new_tenant_id not in SYSTEM_SETTINGS_TABLE:
        SYSTEM_SETTINGS_TABLE[req.new_tenant_id] = get_default_tenant_settings()
        
    return {
        "status": "success", 
        "message": f"企业 [{req.new_tenant_id}] 已成功开通！"
    }