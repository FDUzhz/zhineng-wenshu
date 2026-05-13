"""
知识库管理路由模块。

提供 AI 知识库的 CRUD 操作和语义检索功能：
- 训练数据管理（问答对、DDL、业务规则文档）
- 个人/全局业务规则的录入与检索
- 知识库内容的语义搜索
"""

from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from schemas.payloads import TrainRequest, DocRequest
from core.state import app_state
from core.security import get_current_user
from core.db import get_db
from core.models import Tenant
from core.vanna_custom import normalize_customer_id

from routers.database import _connect_with_source_config

router = APIRouter()


def ensure_vn_instance(tenant_id: str, db: Session):
    """
    确保租户的 Vanna 实例处于就绪状态。

    该函数作为知识库操作的安全拦截器，负责：
    1. 如果实例已存在且连接有效，直接返回并刷新数据隔离条件
    2. 如果实例丢失（如后端重启、配置变更），从数据库恢复数据源连接
    3. 为新恢复的实例注入 CustomerId 隔离条件

    Args:
        tenant_id: 租户唯一标识
        db: 数据库会话

    Returns:
        CustomizedVanna: 就绪的租户专属 VN 实例
    """
    # 1. 缓存命中：实例健在且已知当前连接的数据源
    if tenant_id in app_state.vn_instances and app_state.active_db_names.get(tenant_id):
        vn_instance = app_state.vn_instances[tenant_id]
        # 刷新隔离条件（可能因配置变更而更新）
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
        if normalized_customer_id:
            vn_instance.config['isolation_customer_id'] = normalized_customer_id
            vn_instance.isolation_customer_id = normalized_customer_id
            vn_instance.config['isolation_field_name'] = 'CustomerId'
            vn_instance.isolation_field_name = 'CustomerId'
        return vn_instance

    # 2. 缓存未命中：从数据库查出当前数据源并重新连接
    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant or not tenant.settings:
        raise HTTPException(status_code=400, detail="未找到您的企业配置，请先连接数据源！")

    settings = tenant.settings
    default_source_id = settings.get("default_data_source_id")
    saved_sources = settings.get("saved_data_sources", [])

    source = next((s for s in saved_sources if s.get("id") == default_source_id), None)
    if not source:
        raise HTTPException(status_code=400, detail="未连接任何业务数据库，请先在界面连接！")

    # 重新连接数据库并创建 VN 实例
    _connect_with_source_config(source, tenant_id)
    vn_instance = app_state.vn_instances[tenant_id]

    # 注入数据隔离条件
    normalized_customer_id = normalize_customer_id(tenant.id) if tenant else None
    if normalized_customer_id:
        vn_instance.config['isolation_customer_id'] = normalized_customer_id
        vn_instance.isolation_customer_id = normalized_customer_id
        vn_instance.config['isolation_field_name'] = 'CustomerId'
        vn_instance.isolation_field_name = 'CustomerId'

    return vn_instance


@router.get("/api/training")
async def get_training_data(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    获取当前租户的全部训练数据。

    过滤掉 DDL 类型的训练数据（表结构由系统自动管理），
    仅返回用户手动训练的问答对和业务规则文档。
    """
    tenant_id = current_user["tenant_id"]
    try:
        real_vn = ensure_vn_instance(tenant_id, db)
        df = real_vn.get_training_data()

        if df is None or df.empty:
            return []
        df = df.fillna("")
        # 过滤 DDL：表结构由 train_tables 自动管理，不在此展示
        if 'training_data_type' in df.columns:
            df = df[df['training_data_type'] != 'ddl']
        # 过滤 content 中以 CREATE 开头的 DDL 语句
        if 'content' in df.columns:
            df = df[~df['content'].astype(str).str.strip().str.upper().str.startswith('CREATE')]
        return df.to_dict(orient='records')
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/training")
def add_training(req: TrainRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    添加一条问答对训练数据到向量库。

    训练后 LLM 在生成 SQL 时会参考相似问题的历史 SQL 作为 Few-Shot 示例。
    """
    tenant_id = current_user["tenant_id"]
    real_vn = ensure_vn_instance(tenant_id, db)
    real_vn.train(question=req.question, sql=req.sql)
    return {"status": "success"}


@router.delete("/api/training/{train_id}")
def delete_training(train_id: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    删除指定 ID 的训练数据（问答对或业务规则）。
    """
    tenant_id = current_user["tenant_id"]
    real_vn = ensure_vn_instance(tenant_id, db)
    real_vn.remove_training_data(id=train_id)
    return {"status": "success"}


@router.post("/api/train_doc")
async def train_business_rule(req: DocRequest, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    录入一条业务规则文档到向量库。

    支持两种作用域：
    - global: 全局规则，本租户所有用户可见，以 [GLOBAL] 前缀标记
    - personal: 个人规则，仅当前用户可见，以 [USER:username] 前缀标记

    规则内容会被向量化并存入 ChromaDB 的 documentation 集合，
    在 SQL 生成时通过混合检索（向量 + 关键词）召回匹配的规则。
    """
    tenant_id = current_user["tenant_id"]
    username = current_user["username"]

    if not req.content or not req.content.strip():
        raise HTTPException(status_code=400, detail="规则内容不能为空")
    try:
        # 按作用域添加前缀标记，用于后续检索时的权限过滤
        prefix = f"[USER:{username}]" if req.scope == "personal" else "[GLOBAL]"
        final_text = f"{prefix} {req.content.strip()}"

        real_vn = ensure_vn_instance(tenant_id, db)
        real_vn.train(documentation=final_text)
        return {"status": "success", "message": f"成功将{'个人' if req.scope == 'personal' else '全局'}业务规则录入 AI 大脑"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"录入失败: {str(e)}")


@router.get("/api/search_kb")
async def search_knowledge_base(q: str, current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    搜索知识库中的问答对（SQL 类型训练数据）。

    基于语义相似度检索与查询最相关的历史问答对，
    返回其 question 和 sql 内容供前端展示和参考。
    """
    tenant_id = current_user["tenant_id"]
    if not q or not q.strip():
        return {"data": []}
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
    业务规则与术语（Documentation）专属语义检索接口。

    与 search_kb 的区别：此接口仅检索 documentation 集合，
    用于查找匹配的业务术语定义和业务规则，而非 SQL 示例。
    """
    tenant_id = current_user["tenant_id"]
    if not q or not q.strip():
        return {"status": "success", "data": []}

    try:
        real_vn = ensure_vn_instance(tenant_id, db)

        # 调用 Vanna 的 documentation 专用检索方法
        similar_docs = real_vn.get_related_documentation(question=q) or []

        # 将纯文本字符串列表包装为前端 Table 可渲染的统一格式
        results = []
        for i, doc in enumerate(similar_docs):
            results.append({
                "id": f"search_doc_{i}",
                "content": doc,
                "training_data_type": "documentation"
            })

        return {"status": "success", "data": results}

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"业务规则检索失败: {str(e)}")
