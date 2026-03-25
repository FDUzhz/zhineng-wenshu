from fastapi import APIRouter, HTTPException
from schemas.payloads import LoginRequest, RoleUpdateRequest, AddUserRequest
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
        "role": user["role"]
    }

@router.get("/api/users")
async def get_system_users():
    return [
        {
            "username": k,
            "role": v["role"]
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
        "role": req.role
    }
    return {"status": "success"}