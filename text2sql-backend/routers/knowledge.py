from fastapi import APIRouter, HTTPException
from schemas.payloads import TrainRequest, DocRequest
from core.state import app_state

router = APIRouter()

@router.get("/api/training")
async def get_training_data():
    try:
        df = app_state.vn.get_training_data()
        if df.empty: return []
        df = df.fillna("")
        if 'training_data_type' in df.columns:
            df = df[df['training_data_type'] != 'ddl']
        if 'content' in df.columns:
            df = df[~df['content'].astype(str).str.strip().str.upper().str.startswith('CREATE')]
        return df.to_dict(orient='records')
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/api/training")
def add_training(req: TrainRequest):
    app_state.vn.train(question=req.question, sql=req.sql)
    return {"status": "success"}

@router.delete("/api/training/{train_id}")
def delete_training(train_id: str):
    app_state.vn.remove_training_data(id=train_id)
    return {"status": "success"}

@router.post("/api/train_doc")
async def train_business_rule(req: DocRequest):
    if not req.content or not req.content.strip():
        raise HTTPException(status_code=400, detail="规则内容不能为空")
    try:
        prefix = f"[USER:{req.username}]" if req.scope == "personal" else "[GLOBAL]"
        final_text = f"{prefix} {req.content.strip()}"
        
        app_state.vn.train(documentation=final_text)
        return {"status": "success", "message": f"成功将{ '个人' if req.scope == 'personal' else '全局' }业务规则录入 AI 大脑"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"录入失败: {str(e)}")

@router.get("/api/search_kb")
async def search_knowledge_base(q: str):
    if not q or not q.strip(): return {"data": []}
    try:
        similar_sqls = app_state.vn.get_similar_question_sql(q)
        results = []
        for i, item in enumerate(similar_sqls):
            results.append({
                "id": f"search_{i}",
                "question": item.get('question', ''),
                "content": item.get('sql', ''),
                "training_data_type": "sql"
            })
        return {"data": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"检索失败: {str(e)}")