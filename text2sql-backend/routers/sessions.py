"""
会话与仪表板持久化路由模块。

提供对话记录和仪表板的云端同步 API：
- 会话 (ChatSession)：存储用户与 AI 的完整对话历史，支持跨设备恢复
- 仪表板 (Dashboard)：存储图表小部件的布局和数据源配置

所有操作均基于复合主键 (tenant_id, username) 进行租户隔离。
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
import datetime

from openai import OpenAI
from core.db import get_db
from core.config import get_effective_tenant_settings, get_platform_settings
from core.models import ChatSession, Dashboard, Tenant
from core.security import get_current_user
from schemas.payloads import SessionSyncRequest, DashboardSyncRequest, SessionTitleRequest

router = APIRouter()


def _tenant_effective_settings(db: Session, tenant: Tenant | None) -> dict:
    return get_effective_tenant_settings(tenant.settings if tenant else None, get_platform_settings(db))


# ==========================================
# 1. 对话记录云端同步 API
# ==========================================


@router.get("/api/sessions")
def get_sessions(db_name: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前用户在指定数据源下的所有会话列表。

    按更新时间倒序排列，返回前端可直接渲染的结构化数据。

    Args:
        db_name: 数据源名称（筛选特定数据库下的会话）

    Returns:
        list[dict]: 含 id, title, messages, timestamp 的会话数组
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    sessions = db.query(ChatSession).filter(
        ChatSession.tenant_id == tenant_id,
        ChatSession.username == username,
        ChatSession.db_name == db_name
    ).order_by(ChatSession.updated_at.desc()).all()

    result = []
    for s in sessions:
        result.append({
            "id": s.id,
            "title": s.title,
            "messages": s.messages if s.messages else [],
            "timestamp": int(s.updated_at.timestamp() * 1000) if s.updated_at else 0
        })
    return result


@router.post("/api/sessions/sync")
def sync_session(req: SessionSyncRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    同步单个会话到云端。

    若会话 ID 已存在则更新标题和消息，否则创建新会话记录。
    通过 (id, tenant_id, username) 三元组确保会话归属正确。

    Args:
        req: 含 id, title, db_name, messages 的会话同步请求
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    session_db = db.query(ChatSession).filter(
        ChatSession.id == req.id,
        ChatSession.tenant_id == tenant_id,
        ChatSession.username == username
    ).first()

    if not session_db:
        # 新会话：创建记录
        session_db = ChatSession(
            id=req.id,
            title=req.title,
            db_name=req.db_name,
            username=username,
            tenant_id=tenant_id,
            messages=req.messages,
            updated_at=datetime.datetime.utcnow()
        )
        db.add(session_db)
    else:
        # 已有会话：更新标题和消息
        session_db.title = req.title
        session_db.messages = req.messages
        session_db.updated_at = datetime.datetime.utcnow()

    db.commit()
    return {"status": "success"}


@router.post("/api/sessions/{session_id}/title")
def summarize_session_title(
    session_id: str,
    req: SessionTitleRequest,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """为会话异步生成问题概述标题。

    回答完成后由前端 fire-and-forget 调用：用 LLM 将用户问题概括为
    简短标题并持久化，随后刷新左侧历史列表。LLM 失败时回退为截断的
    问题原文，保证标题始终有意义，且不占用问答主链路耗时。
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    session_db = db.query(ChatSession).filter(
        ChatSession.id == session_id,
        ChatSession.tenant_id == tenant_id,
        ChatSession.username == username,
    ).first()
    if not session_db:
        raise HTTPException(status_code=404, detail="会话不存在或无权访问")

    title = _generate_session_title(db, current_user, req.question) or _fallback_session_title(req.question)
    session_db.title = title
    session_db.updated_at = datetime.datetime.utcnow()
    db.commit()
    return {"session_id": session_id, "title": title}


def _generate_session_title(db: Session, current_user: dict, question: str) -> str | None:
    """用租户默认 LLM 将问题概括为 ≤12 字标题；任何异常返回 None。"""
    try:
        tenant = db.query(Tenant).filter(Tenant.id == current_user["tenant_id"]).first()
        settings = _tenant_effective_settings(db, tenant)
        saved_llms = settings.get("saved_llms", [])
        if not saved_llms:
            return None
        default_id = settings.get("default_llm_id", "")
        llm = next((item for item in saved_llms if item["id"] == default_id), None) or saved_llms[0]
        client = OpenAI(api_key=llm["api_key"], base_url=llm["base_url"])
        response = client.chat.completions.create(
            model=llm["model"],
            messages=[{
                "role": "user",
                "content": (
                    "把下面的用户问题概括成一个不超过 12 个字的会话标题，"
                    "只输出标题本身，不要标点、引号或任何解释。\n\n问题：" + str(question)
                ),
            }],
            temperature=0.2,
            max_tokens=32,
        )
        content = (response.choices[0].message.content or "").strip().strip('"“” \t\n')
        return content[:24] if content else None
    except Exception:
        return None


def _fallback_session_title(question: str) -> str:
    """回退：截断问题原文作为标题。"""
    text = str(question or "").strip().rstrip("。！？!?；;，, ")
    return text[:24] + ("…" if len(text) > 24 else "")


@router.delete("/api/sessions/{session_id}")
def delete_session(session_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    删除指定会话。

    通过 (id, tenant_id, username) 三重校验确保用户只能删除自己的会话。
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    db.query(ChatSession).filter(
        ChatSession.id == session_id,
        ChatSession.tenant_id == tenant_id,
        ChatSession.username == username
    ).delete()
    db.commit()
    return {"status": "success"}


# ==========================================
# 2. 数据看板云端同步 API
# ==========================================


@router.get("/api/dashboards")
def get_dashboards(db_name: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前用户在指定数据源下的所有仪表板。

    Args:
        db_name: 数据源名称

    Returns:
        list[dict]: 含 id, name, items 的仪表板数组
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    dashboards = db.query(Dashboard).filter(
        Dashboard.tenant_id == tenant_id,
        Dashboard.username == username,
        Dashboard.db_name == db_name
    ).all()

    result = []
    for d in dashboards:
        result.append({
            "id": d.id,
            "name": d.name,
            "items": d.items if d.items else []
        })
    return result


@router.post("/api/dashboards/sync")
def sync_dashboards(db_name: str, req: List[DashboardSyncRequest], current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    批量同步仪表板到云端。

    采用对比更新策略：
    - 前端传来的仪表板：更新已有或创建新记录
    - 前端未包含的已有仪表板：删除（前端已移除）

    此策略确保前端为单一数据源，避免版本冲突。
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    # 获取当前已有的所有仪表板
    existing = db.query(Dashboard).filter(
        Dashboard.tenant_id == tenant_id,
        Dashboard.username == username,
        Dashboard.db_name == db_name
    ).all()
    existing_ids = {d.id: d for d in existing}

    req_ids = set()
    for d_req in req:
        req_ids.add(d_req.id)
        if d_req.id in existing_ids:
            # 更新已有仪表板
            existing_ids[d_req.id].name = d_req.name
            existing_ids[d_req.id].items = d_req.items
        else:
            # 创建新仪表板
            new_d = Dashboard(
                id=d_req.id,
                name=d_req.name,
                db_name=db_name,
                username=username,
                tenant_id=tenant_id,
                items=d_req.items
            )
            db.add(new_d)

    # 删除前端已移除的仪表板
    for e_id, e_obj in existing_ids.items():
        if e_id not in req_ids:
            db.delete(e_obj)

    db.commit()
    return {"status": "success"}
