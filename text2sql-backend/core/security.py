"""
JWT 认证与授权模块。

提供 Token 签发和校验功能，所有 API 端点通过 get_current_user 依赖注入
获取当前登录用户的身份信息（含 tenant_id）。
"""

import jwt
from datetime import datetime, timedelta
from fastapi import HTTPException, Security, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from core.settings import get_settings

_settings = get_settings()

SECRET_KEY = _settings.jwt_secret_key
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = _settings.jwt_expire_minutes

# HTTPBearer 安全方案：从 Authorization: Bearer <token> 头提取 Token
security = HTTPBearer()


def create_access_token(data: dict):
    """
    签发 JWT Token。

    将用户身份信息（username, tenant_id, role）编码为不可篡改的 Token，
    并设置过期时间。

    Args:
        data: 待编码的用户信息字典，必须包含 sub, tenant_id, role 字段

    Returns:
        str: 签发的 JWT Token 字符串
    """
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def get_current_user(credentials: HTTPAuthorizationCredentials = Security(security)):
    """
    FastAPI 依赖注入：解密并校验前端传来的 JWT Token。

    从 Authorization 头提取 Bearer Token，验证签名和过期时间，
    返回包含用户身份的 payload 字典。

    Args:
        credentials: FastAPI HTTPBearer 自动提取的凭证

    Returns:
        dict: 包含 sub, tenant_id, role 的用户身份信息

    Raises:
        HTTPException 401: Token 过期或无效
    """
    token = credentials.credentials
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="非法的安全凭证，拒绝访问")
