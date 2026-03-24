from fastapi import APIRouter, HTTPException
from schemas.payloads import LoginRequest, RoleUpdateRequest, AddUserRequest, HideSQLSettingRequest
from core.config import SYSTEM_USERS_TABLE

router = APIRouter()

@router.post("/api/login")
async def system_login(req: LoginRequest):
    user = SYSTEM_USERS_TABLE.get(req.username)
    if not user or user["password"] != req.password:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    return {
        "status": "success",
        "username": req.username,
        "role": user["role"],
        "hide_sql_source": bool(user.get("hide_sql_source", False))
    }

@router.get("/api/users")
async def get_system_users():
    return [
        {
            "username": k,
            "role": v["role"],
            "hide_sql_source": bool(v.get("hide_sql_source", False))
        }
        for k, v in SYSTEM_USERS_TABLE.items()
    ]

@router.put("/api/users/{username}/role")
async def update_user_role(username: str, req: RoleUpdateRequest):
    if username not in SYSTEM_USERS_TABLE:
        raise HTTPException(status_code=404, detail="用户不存在")
    if username == "admin" and req.role != "admin":
        raise HTTPException(status_code=403, detail="无法降级初始超级管理员")
    SYSTEM_USERS_TABLE[username]["role"] = req.role
    return {"status": "success", "message": f"成功将 {username} 的权限修改为 {req.role}"}

@router.post("/api/users")
async def add_system_user(req: AddUserRequest):
    if req.username in SYSTEM_USERS_TABLE:
        raise HTTPException(status_code=400, detail="该用户名已存在")
    SYSTEM_USERS_TABLE[req.username] = {
        "password": req.password,
        "role": req.role,
        "hide_sql_source": bool(req.hide_sql_source)
    }
    return {"status": "success"}

@router.put("/api/users/{username}/hide_sql")
async def update_user_hide_sql(username: str, req: HideSQLSettingRequest):
    operator_username = (req.operator_username or "").strip()
    if not operator_username:
        raise HTTPException(status_code=401, detail="缺少操作者身份，请重新登录后重试")

    operator = SYSTEM_USERS_TABLE.get(operator_username)
    if not operator or operator.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅系统管理员(admin)可修改 SQL 源码可见性")

    if username not in SYSTEM_USERS_TABLE:
        raise HTTPException(status_code=404, detail="用户不存在")
    SYSTEM_USERS_TABLE[username]["hide_sql_source"] = bool(req.hide_sql_source)
    action = "隐藏" if req.hide_sql_source else "显示"
    return {"status": "success", "message": f"已将 {username} 的 SQL 源码权限设置为：{action}"}