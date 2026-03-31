from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
import datetime

from core.db import get_db
from core.models import ChatSession, Dashboard
from core.security import get_current_user
from schemas.payloads import SessionSyncRequest, DashboardSyncRequest

router = APIRouter()

# ==========================================
# 1. 对话记录云端同步 API
# ==========================================

@router.get("/api/sessions")
def get_sessions(db_name: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]
    
    sessions = db.query(ChatSession).filter(
        ChatSession.tenant_id == tenant_id,
        ChatSession.username == username,
        ChatSession.db_name == db_name
    ).order_by(ChatSession.updated_at.desc()).all()
    
    # 格式化为前端 App.jsx 能直接用的结构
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
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]
    
    session_db = db.query(ChatSession).filter(
        ChatSession.id == req.id,
        ChatSession.tenant_id == tenant_id,
        ChatSession.username == username
    ).first()
    
    if not session_db:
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
        session_db.title = req.title
        session_db.messages = req.messages
        session_db.updated_at = datetime.datetime.utcnow()
        
    db.commit()
    return {"status": "success"}

@router.delete("/api/sessions/{session_id}")
def delete_session(session_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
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
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]
    
    # 商业级同步策略：对比更新，多余的删除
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
            existing_ids[d_req.id].name = d_req.name
            existing_ids[d_req.id].items = d_req.items
        else:
            new_d = Dashboard(
                id=d_req.id,
                name=d_req.name,
                db_name=db_name,
                username=username,
                tenant_id=tenant_id,
                items=d_req.items
            )
            db.add(new_d)
            
    # 删除前端已经删掉的看板
    for e_id, e_obj in existing_ids.items():
        if e_id not in req_ids:
            db.delete(e_obj)
            
    db.commit()
    return {"status": "success"}