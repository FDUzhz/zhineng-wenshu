from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from schemas.payloads import TrainRequest, DocRequest
from core.state import app_state
from core.security import get_current_user
from core.db import get_db
from core.models import Tenant
from core.vanna_custom import normalize_customer_id

# 引入 database.py 中的连接器
from routers.database import _connect_with_source_config

router = APIRouter()

# 封杀幽灵目录，强制重连真实的物理隔离仓
def ensure_vn_instance(tenant_id: str, db: Session):
    # 1. 如果实例健在，且明确知道当前连接的数据库名，直接返回
    if tenant_id in app_state.vn_instances and app_state.active_db_names.get(tenant_id):
        vn_instance = app_state.vn_instances[tenant_id]
        # 确保每次都有正确的隔离条件
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
        if normalized_customer_id:
            vn_instance.config['isolation_customer_id'] = normalized_customer_id
            vn_instance.isolation_customer_id = normalized_customer_id
            vn_instance.config['isolation_field_name'] = 'CustomerId'
            vn_instance.isolation_field_name = 'CustomerId'
        return vn_instance
    
    # 2. 如果实例丢失（比如改了全局配置被清理，或后端刚重启），必须去数据库查出当前的数据源并强行热启动！
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant or not tenant.settings:
        raise HTTPException(status_code=400, detail="未找到您的企业配置，请先连接数据源！")
        
    settings = tenant.settings
    default_source_id = settings.get("default_data_source_id")
    saved_sources = settings.get("saved_data_sources", [])
    
    source = next((s for s in saved_sources if s.get("id") == default_source_id), None)
    if not source:
        raise HTTPException(status_code=400, detail="未连接任何业务数据库，请先在界面连接！")
        
    # 重新注入真实的配置，彻底告别 chroma_default_tenant
    _connect_with_source_config(source, tenant_id)
    vn_instance = app_state.vn_instances[tenant_id]
    
    # 💡 注入隔离条件
    normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
    if normalized_customer_id:
        vn_instance.config['isolation_customer_id'] = normalized_customer_id
        vn_instance.isolation_customer_id = normalized_customer_id
        vn_instance.config['isolation_field_name'] = 'CustomerId'
        vn_instance.isolation_field_name = 'CustomerId'
    
    return vn_instance


@router.get("/api/training")
async def get_training_data(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    try:
        # 使用安全拦截器获取大脑
        real_vn = ensure_vn_instance(tenant_id, db)
        df = real_vn.get_training_data()
        
        if df is None or df.empty: return []
        df = df.fillna("")
        if 'training_data_type' in df.columns:
            df = df[df['training_data_type'] != 'ddl']
        if 'content' in df.columns:
            df = df[~df['content'].astype(str).str.strip().str.upper().str.startswith('CREATE')]
        return df.to_dict(orient='records')
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/training")
def add_training(req: TrainRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    real_vn = ensure_vn_instance(tenant_id, db)
    real_vn.train(question=req.question, sql=req.sql)
    return {"status": "success"}

@router.delete("/api/training/{train_id}")
def delete_training(train_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    real_vn = ensure_vn_instance(tenant_id, db)
    real_vn.remove_training_data(id=train_id)
    return {"status": "success"}

@router.post("/api/train_doc")
async def train_business_rule(req: DocRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]
    
    if not req.content or not req.content.strip():
        raise HTTPException(status_code=400, detail="规则内容不能为空")
    try:
        prefix = f"[USER:{username}]" if req.scope == "personal" else "[GLOBAL]"
        final_text = f"{prefix} {req.content.strip()}"
        
        real_vn = ensure_vn_instance(tenant_id, db)
        real_vn.train(documentation=final_text)
        return {"status": "success", "message": f"成功将{ '个人' if req.scope == 'personal' else '全局' }业务规则录入 AI 大脑"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"录入失败: {str(e)}")

@router.get("/api/search_kb")
async def search_knowledge_base(q: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    tenant_id = current_user["tenant_id"]
    if not q or not q.strip(): return {"data": []}
    try:
        real_vn = ensure_vn_instance(tenant_id, db)
        similar_sqls = real_vn.get_similar_question_sql(q)
        results = []
        for i, item in enumerate(similar_sqls):
            results.append({
                "id": f"search_{i}",
                "question": item.get("question", ""),
                "content": item.get("sql", ""),
                "training_data_type": "sql"
            })
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    
@router.get("/api/search_doc")
async def search_knowledge_documentation(q: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    业务规则与术语（Documentation）专属语义检索接口
    """
    tenant_id = current_user["tenant_id"]
    if not q or not q.strip(): 
        return {"status": "success", "data": []}
        
    try:
        # 1. 唤醒带有当前租户隔离安全防线的 AI 大脑实例
        real_vn = ensure_vn_instance(tenant_id, db)
        
        # 2. 调用 Vanna 专门检索文档集合 (documentation)
        similar_docs = real_vn.get_related_documentation(question=q) or []
        
        # 3. 将返回的纯文本字符串列表，包装成前端 Table 可以渲染的统一 JSON 格式
        results = []
        for i, doc in enumerate(similar_docs):
            results.append({
                "id": f"search_doc_{i}",           # 临时伪造一个 ID 供表格 rowKey 使用
                "content": doc,                    # 文档的实际内容
                "training_data_type": "documentation"
            })
            
        return {"status": "success", "data": results}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"业务规则检索失败: {str(e)}")