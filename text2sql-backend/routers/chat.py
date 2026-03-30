import re, json, random, os
from fastapi import APIRouter, HTTPException
from schemas.payloads import AskRequest, RunSQLRequest, AnalyzeRequest, RefreshSuggestionsRequest, ExtractRuleRequest, AnswerFeedbackRequest
from core.state import app_state
from core.config import DATA_DIR
import concurrent.futures
import time
from pydantic import BaseModel
from openai import OpenAI
from threading import Lock
from fastapi import Depends
from core.security import get_current_user

router = APIRouter()
FEEDBACK_FILE = os.path.join(DATA_DIR, "answer_feedback.json")
feedback_lock = Lock()

def load_feedback_records():
    if not os.path.exists(FEEDBACK_FILE):
        return []
    try:
        with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []

def save_feedback_records(records: list):
    with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

def build_feedback_instruction(username: str) -> str:
    records = load_feedback_records()
    if not records:
        return ""

    current_user = username or "default_user"
    user_records = [r for r in records if r.get("username") == current_user]
    liked = [r for r in reversed(user_records) if r.get("feedback_type") == "like"][:3]
    disliked = [r for r in reversed(user_records) if r.get("feedback_type") == "dislike"][:3]

    if not liked and not disliked:
        return ""

    lines = ["【用户反馈学习偏好】"]
    if liked:
        lines.append("用户近期点赞偏好（优先参考）：")
        for idx, item in enumerate(liked, start=1):
            q = (item.get("query") or "").strip()[:80]
            a = (item.get("answer") or "").strip().replace("\n", " ")[:120]
            lines.append(f"{idx}. 问题: {q}；用户认可的回答风格: {a}")

    if disliked:
        lines.append("用户近期点踩问题（避免重复）：")
        for idx, item in enumerate(disliked, start=1):
            q = (item.get("query") or "").strip()[:80]
            a = (item.get("answer") or "").strip().replace("\n", " ")[:120]
            lines.append(f"{idx}. 问题: {q}；不满意点参考: {a}")

    lines.append("请在本次回答中尽量贴合用户点赞风格，并避免重现点踩中的表达或推理方式。")
    return "\n".join(lines)

# SQL 安全与限流拦截器
def enforce_sql_limit(sql: str, max_limit: int = 500) -> str:
    """
    如果用户没有带 LIMIT，且不是纯聚合查询，则强行加上 LIMIT
    """
    clean_sql = sql.strip().strip(";")
    upper_sql = clean_sql.upper()
    
    # 如果不是 SELECT 语句，或者已经包含了 LIMIT，则直接放行
    if not upper_sql.startswith("SELECT") or "LIMIT" in upper_sql:
        return clean_sql

    # 如果是纯聚合查询 (COUNT, SUM, AVG)，通常只会返回 1 行，安全，直接放行
    # 用简单的正则做一个粗略判断，也可用 sqlglot 库做 AST 解析
    if re.match(r'^SELECT\s+(COUNT|SUM|AVG|MAX|MIN)\s*\(', upper_sql) and "GROUP BY" not in upper_sql:
        return clean_sql

    # 强行加上 LIMIT 熔断
    print(f"[安全防御] 拦截到无限制查询，已自动追加 LIMIT {max_limit}")
    return f"{clean_sql} LIMIT {max_limit}"

@router.post("/api/ask")
def ask_database(request: AskRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"] # 提取绝对安全的用户名身份
    
    try:
        # ===================================================================
        # 物理隔离，为当前请求动态挂载专属大模型节点
        from core.config import SYSTEM_SETTINGS_TABLE, get_default_tenant_settings
        tenant_settings = SYSTEM_SETTINGS_TABLE.setdefault(tenant_id, get_default_tenant_settings())
        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")

        # 优先用用户前端传过来的专属 llm_id，如果没有，用系统默认的
        target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        if not target_llm:
            raise HTTPException(status_code=400, detail="系统未配置可用大模型，请联系管理员。")

        from openai import OpenAI
        new_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])

        # 动态重置当前企业专属 Vanna 实例的 AI 大脑
        tenant_vn = app_state.get_vn(tenant_id)
        tenant_vn.client = new_client
        tenant_vn.model = target_llm["model"]
        tenant_vn.config['model'] = target_llm["model"]
        # ===================================================================

        context_lines = []
        for m in request.history[-tenant_settings.get("context_len", 4):]:
            if m.get('role') == 'user':
                context_lines.append(f"用户提问: {m.get('content', '')}")
            elif m.get('role') == 'system' and m.get('sql'):
                context_lines.append(f"AI上一次生成的SQL: {m.get('sql')}")

        context_str = "【历史对话上下文】\n" + "\n".join(context_lines) + "\n================\n" if context_lines else ""
        
        # 强制使用可信的 username
        feedback_instruction = build_feedback_instruction(username) 
        
        # 去掉多余的 (request.tenant_id) 导致的方法调用错误
        original_get_docs = tenant_vn.get_related_documentation
        
        def filtered_get_docs(*args, **kwargs):
            raw_docs = original_get_docs(*args, **kwargs)
            valid_docs = []
            for d in raw_docs:
                # 强制使用可信的 username
                if d.startswith(f"[USER:{username}]"):
                    valid_docs.append(d) 
                elif d.startswith("[GLOBAL]"):
                    valid_docs.append(d) 
                elif not d.startswith("[USER:"):
                    valid_docs.append(d) 
            return valid_docs
            
        try:
            tenant_vn.get_related_documentation = filtered_get_docs
        
            clarify_instruction = f"""
            【致命红线指令：反脑补与伪SQL劫持】
            请仔细检查用户的提问中是否包含特定的“业务口径”、“黑话”或“指标定义”（例如：活跃、高消费、流失等）。
            1. 检查上述上下文和业务规则中，是否已经提供了该词汇的明确计算逻辑。
            2. 如果【没有】提供，你【绝对禁止】使用通用常识去猜测它的含义并生成真实的查询 SQL！
            3. 实体隔离原则：如果你在业务规则中查到了“【实体A】的口径是XXX”，但用户当前查询的主体是“【实体B】”，【绝对禁止】将 A 的规则套用在 B 身上！
            4. 【多租户规则优先级】：如果检索到的业务规则中，带有 [USER:{username}] 的个人规则与 [GLOBAL] 全局规则对同一个术语定义发生冲突，你【必须】无视全局规则，绝对以个人专属规则为准！
            5. 由于系统格式限制，当你遇到未定义的术语时，请你强制输出以下这段合法的伪 SQL 语句作为警报：
               SELECT 'CLARIFY: 请问您对【该未知术语】的准确定义是什么？'
            """

            final_query = f"{context_str}\n{feedback_instruction}\n\n{clarify_instruction}\n\n基于上述信息，请回答当前最新问题: {request.query}"
            raw_sql = tenant_vn.generate_sql(question=final_query, allow_llm_to_see_data=True)
        
        finally:
            tenant_vn.get_related_documentation = original_get_docs
        
        if "CLARIFY:" in raw_sql:
            match = re.search(r"CLARIFY:\s*(.*?)('|\"|$)", raw_sql)
            clarify_msg = match.group(1).strip() if match else "请问您对提问中的业务术语具体是怎么定义的？"
            return {"message": clarify_msg, "sql": None, "data": [], "chart_suggestion": None, "suggestions": []}
            
        clean_sql = re.sub(r'```sql\n?|```', '', raw_sql, flags=re.IGNORECASE).strip()
        
        if not re.match(r'^(SELECT|WITH)\b', clean_sql, re.IGNORECASE) or "无法生成" in clean_sql or "抱歉" in clean_sql:
            return {
                "title": "AI 缺少判断依据", 
                "message": clean_sql,
                "sql": None, 
                "data": [], 
                "chart_suggestion": None, 
                "suggestions": []
            }
            
        if not tenant_vn.is_sql_safe(clean_sql): 
            return {"message": clean_sql, "sql": None, "data": [], "chart_suggestion": None, "suggestions": []}
            
        try:
            safe_sql = enforce_sql_limit(clean_sql, max_limit=tenant_settings.get("max_limit", 500))
            timeout_sec = float(tenant_settings.get("timeout", 30)) 
            
            print(f"[安全引擎] 准备连接数据库，当前设定的物理熔断阈值: {timeout_sec} 秒")
            print(f"[执行 SQL] {safe_sql}")

            start_time = time.time()
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            future = executor.submit(tenant_vn.run_sql, safe_sql)
            
            try:
                df = future.result(timeout=timeout_sec)
                executor.shutdown(wait=False) 
                elapsed_time = time.time() - start_time
                print(f"[性能探针] SQL 执行完毕，实际底层耗时: {elapsed_time:.4f} 秒")
            except concurrent.futures.TimeoutError:
                executor.shutdown(wait=False, cancel_futures=True) 
                elapsed_time = time.time() - start_time
                print(f"[安全引擎] 触发物理熔断，耗时到达 {elapsed_time:.4f} 秒，已被主线程强行拔网线")
                return {
                    "title": "安全系统强行熔断", 
                    "message": f"当前 SQL 在底层数据库执行已超过设定的 **{timeout_sec} 秒** 安全阈值，为防止把数据库拖垮，小蜂已强行掐断了本次查询！\n\n**建议优化方案：**\n1. 在提问中增加更精确的时间范围（如：仅限最近3天）。\n2. 让 AI 避免查询全量明细，改为查询统计指标。", 
                    "sql": safe_sql,
                    "data": [], 
                    "chart_suggestion": "text_only", 
                    "suggestions": []
                }
        except Exception as e:
            return {
                "title": "SQL执行失败", "message": f"错误信息：{str(e)}", 
                "sql": clean_sql, "data": [], "chart_suggestion": None, "suggestions": []
            }
            
        df = df.replace({float('nan'): None})
        json_data = df.to_dict(orient='records')

        message = f"为您找到 {len(json_data)} 条数据分析结果："
        suggestions = []
        title = "数据洞察"
        chart_suggestion = 'table' 
        actual_model = target_llm["model"]
        real_prompt_tokens = 0

        try:
            sample_keys = list(json_data[0].keys()) if json_data else []
            has_numeric = False
            if json_data:
                for k, v in json_data[0].items():
                    if isinstance(v, (int, float)) or (isinstance(v, str) and v.replace('.', '', 1).isdigit()):
                        has_numeric = True
                        break
            
            current_limit = tenant_settings.get("max_limit", 500)
            is_truncated = len(json_data) >= current_limit
            
            count_info = f"共 {len(json_data)} 条"
            if is_truncated:
                count_info += f"（⚠️警报：由于全局安全阈值，底层数据已被强制截断为 {current_limit} 条。这并非真实的数据库全量！）"

            llm_prompt = f"""
            用户问题：{request.query} 
            SQL执行结果：{count_info}
            数据包含的列名：{sample_keys}
            【系统物理判定：该数据是否包含数值型指标？】：{'是' if has_numeric else '否'}
            前3条数据样本：{json_data[:3]}
            
            请严格按JSON格式输出以下字段：
            {{
                "title": "概括性标题(限10字内)", 
                "message": "一句话回答用户。如果系统提示了数据被截断，你【必须】在回复中明确说明'受单次查询最大返回行数限制，仅为您展示前 {current_limit} 条记录'，绝不能误导用户这是真实全量！", 
                "chart": "建议的渲染模式",
                "suggestions": ["追问1", "追问2"]
            }}
            
            【chart字段极度严苛的红线规则】：
            1. 仅限可选值：table, bar, line, pie
            2. 【一票否决】：如果【系统物理判定】为“否”，【强制】输出 table，绝对禁止画图！
            3. 【一票否决】：如果用户明确是在查“明细”、“名单”或数据只有 1 条，【强制】输出 table！
            4. 【强烈建议画图】：如果【系统物理判定】为“是”，且含有分类维度，请务必选择 bar, line 或 pie！
            """
            
            # 使用专属的 new_client 发起请求，不使用全局的 app_state.client，防止并发串库
            response = new_client.chat.completions.create(
                model=target_llm["model"], 
                messages=[{"role": "user", "content": llm_prompt}], 
                temperature=tenant_settings.get("temperature", 0.1)
            )

            real_prompt_tokens = response.usage.prompt_tokens
            print(f"[Token 探针] 本次发送上下文真实消耗: {real_prompt_tokens} Tokens")

            # 使用正则安全提取 JSON
            json_str = re.search(r'\{.*\}', response.choices[0].message.content, re.DOTALL)
            if json_str:
                res_dict = json.loads(json_str.group())
                message = res_dict.get("message", message)
                suggestions = res_dict.get("suggestions", [])
                title = res_dict.get("title", title)
                parsed_chart = res_dict.get("chart", "table").lower()
                chart_suggestion = parsed_chart if parsed_chart in ['bar', 'line', 'pie', 'table'] else 'table'

        except Exception as e: 
            print("AI生成总结和图表建议失败:", str(e)) 

        return {
            "title": title, 
            "message": message, 
            "sql": safe_sql, 
            "data": json_data, 
            "chart_suggestion": chart_suggestion, 
            "suggestions": suggestions,
            "actual_model": actual_model, 
            "real_usage": real_prompt_tokens
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"查询失败: {str(e)}")

@router.post("/api/run_sql")
def run_sql_direct(request: RunSQLRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"] # 提取绝对安全的租户ID
    try:
        if not app_state.get_vn(tenant_id).is_sql_safe(request.sql):
            raise HTTPException(status_code=400, detail="禁止执行包含修改或删除指令的 SQL。")
        df = app_state.get_vn(tenant_id).run_sql(request.sql)
        df = df.replace({float('nan'): None})
        json_data = df.to_dict(orient='records')
        chart_suggestion = 'text_only' if len(df) == 1 and len(df.columns) == 1 else 'bar'
        return {"data": json_data, "chart_suggestion": chart_suggestion}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SQL 执行报错: {str(e)}")

@router.post("/api/analyze")
def analyze_data(req: AnalyzeRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    from core.config import SYSTEM_SETTINGS_TABLE, get_default_tenant_settings
    
    # 只读取本企业的专属大模型配置
    tenant_settings = SYSTEM_SETTINGS_TABLE.setdefault(tenant_id, get_default_tenant_settings())
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    
    target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
        
    try:
        prompt = f"""你是一个资深的数据商业分析师。\n提问："{req.query}"\n数据：{json.dumps(req.data, ensure_ascii=False)}\n请写一段专业、深度的业务洞察报告。"""
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        analyze_temp = tenant_settings.get("temperature_analyze", 0.2)
        response = local_client.chat.completions.create(
            model=target_llm["model"], 
            messages=[{"role": "user", "content": prompt}], 
            temperature=analyze_temp)
        return {"insight": response.choices[0].message.content}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"洞察失败: {str(e)}")

@router.post("/api/answer_feedback")
def answer_feedback(req: AnswerFeedbackRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"] # 强制使用 Token 里的用户名，防伪造
    
    feedback_type = (req.feedback_type or "").strip().lower()
    if feedback_type not in ["like", "dislike"]:
        raise HTTPException(status_code=400, detail="feedback_type 仅支持 like 或 dislike")

    record = {
        "username": username,
        "query": req.query,
        "answer": req.answer,
        "sql": req.sql,
        "feedback_type": feedback_type,
        "timestamp": int(time.time()),
        "tenant_id": tenant_id
    }

    with feedback_lock:
        records = load_feedback_records()
        records.append(record)
        if len(records) > 3000:
            records = records[-3000:]
        save_feedback_records(records)

    if feedback_type == "like" and req.sql and req.query:
        try:
            app_state.get_vn(tenant_id).train(question=req.query, sql=req.sql)
        except Exception as e:
            print(f"点赞自动学习写入 SQL 经验库失败: {e}")

    return {"status": "success", "message": "反馈已记录，后续回答会参考您的偏好"}

@router.get("/api/suggestions")
def get_dynamic_suggestions(llm_id: str = None, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    from core.config import SYSTEM_SETTINGS_TABLE, get_default_tenant_settings
    
    tenant_settings = SYSTEM_SETTINGS_TABLE.setdefault(tenant_id, get_default_tenant_settings())
    saved_llms = tenant_settings.get("saved_llms", [])
    default_id = tenant_settings.get("default_llm_id", "")
    
    target_llm = next((llm for llm in saved_llms if llm["id"] == llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

    default_suggestions = [
        {"icon": "📊", "title": "数据概览", "desc": "查询全表总数或核心指标的总和"},
        {"icon": "📈", "title": "趋势分析", "desc": "按时间维度展示核心业务的数据走势"},
        {"icon": "🏆", "title": "排行榜单", "desc": "列出表现最好的 Top 10 数据"},
        {"icon": "⚠️", "title": "异常预警", "desc": "查找低于平均值或状态异常的记录"}
    ]
    try:
        # 使用企业专属的活跃数据库
        current_db = app_state.active_db_names.get(tenant_id)
        if not current_db:
            return default_suggestions

        safe_db_name = current_db.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
        cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{tenant_id}_{safe_db_name}.json")
        
        if os.path.exists(cache_file):
            with open(cache_file, "r", encoding="utf-8") as f: 
                cached_suggestions = json.load(f)
            if len(cached_suggestions) >= 4: 
                return random.sample(cached_suggestions, 4)
            elif len(cached_suggestions) > 0: 
                return cached_suggestions

        if not saved_llms:
            return default_suggestions

        schema_summary = ""
        try:
            df_schema = app_state.get_vn(tenant_id).run_sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20")
            schema_summary = df_schema.to_string()
        except Exception:
            try:
                df_schema = app_state.get_vn(tenant_id).run_sql("SELECT name FROM sqlite_master WHERE type='table' LIMIT 20")
                schema_summary = df_schema.to_string()
            except Exception:
                schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        prompt = f"你是一个资深数据分析师。表结构：\n{schema_summary}\n请推测12个业务问题，输出严格的JSON数组。要求：包含 icon, title, desc 三个字段，其中 icon 必须是 1个 Emoji 表情符号（严禁使用英文单词）。desc只能是一个能被转化成sql的问题，比如不能同时问销售额和订单数，可以问一些能够被绘制成图表的多值统计量。"
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = tenant_settings.get("temperature_suggest", 0.8)
        response = local_client.chat.completions.create(
            model=target_llm["model"], 
            messages=[{"role": "user", "content": prompt}], 
            temperature=suggest_temp
        )
        json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
        
        if json_str:
            suggestions = json.loads(json_str.group(0))
            with open(cache_file, "w", encoding="utf-8") as f: 
                json.dump(suggestions, f, ensure_ascii=False, indent=2)
            return random.sample(suggestions, 4) if len(suggestions) >= 4 else suggestions
            
        return default_suggestions
        
    except Exception as e:
        print(f"⚠️ 自动生成推荐问题失败: {e}")
        return default_suggestions
    

@router.post("/api/refresh_suggestions")
async def refresh_suggestions(req: RefreshSuggestionsRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    try:
        from core.config import SYSTEM_SETTINGS_TABLE, get_default_tenant_settings
        tenant_settings = SYSTEM_SETTINGS_TABLE.setdefault(tenant_id, get_default_tenant_settings())
        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")
        
        target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
            
        current_db = app_state.active_db_names.get(tenant_id)
        if not current_db:
            raise HTTPException(status_code=400, detail="未连接任何数据库")

        print(f"🚀 正在强制请求大模型为 {current_db} 重新生成推荐问题...")
        
        schema_summary = ""
        try:
            training_data = app_state.get_vn(tenant_id).get_training_data()
            if not training_data.empty:
                ddl_df = training_data[training_data['training_data_type'] == 'ddl']
                if not ddl_df.empty:
                    schema_summary = "\n".join(ddl_df['content'].tolist())[:4000]
                    print("✅ 探测到管理员已挂载精准资产，将基于已挂载的表生成推荐问题！")
        except Exception:
            pass

        if not schema_summary:
            print("⚠️ 未探测到挂载资产，执行全局底层嗅探...")
            try:
                df_schema = app_state.get_vn(tenant_id).run_sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20")
                schema_summary = df_schema.to_string()
            except Exception:
                try:
                    df_schema = app_state.get_vn(tenant_id).run_sql("SELECT name FROM sqlite_master WHERE type='table' LIMIT 20")
                    schema_summary = df_schema.to_string()
                except Exception:
                    schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        prompt = f"你是一个资深数据分析师。表结构：\n{schema_summary}\n请推测12个业务问题，输出严格的JSON数组。要求：包含 icon, title, desc 三个字段，其中 icon 必须是 1个 Emoji 表情符号（严禁使用英文单词）。desc只能是一个能被转化成sql的问题，比如不能同时问销售额和订单数，可以问一些能够被绘制成图表的多值统计量。"
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = tenant_settings.get("temperature_suggest", 0.8)
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=suggest_temp
        )
        
        import re, json
        json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
        if not json_str:
            raise Exception("大模型返回的格式不是有效 JSON 数组")
            
        questions_list = json.loads(json_str.group(0))
        
        safe_db_name = current_db.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
        import os
        # 缓存文件名必须加上 tenant_id 防止不同租户覆盖
        cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{tenant_id}_{safe_db_name}.json")
        
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(questions_list, f, ensure_ascii=False, indent=2)
            
        import random
        return {"status": "success", "data": random.sample(questions_list, min(4, len(questions_list)))}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重新生成推荐问题失败: {str(e)}")
    

@router.post("/api/extract_rule")
def extract_business_rule(req: ExtractRuleRequest, current_user: dict = Depends(get_current_user)):
    tenant_id = current_user["tenant_id"]
    username = current_user["username"] # 使用绝对安全的用户名
    
    try:
        from core.config import SYSTEM_SETTINGS_TABLE, get_default_tenant_settings
        tenant_settings = SYSTEM_SETTINGS_TABLE.setdefault(tenant_id, get_default_tenant_settings())

        saved_llms = tenant_settings.get("saved_llms", [])
        default_id = tenant_settings.get("default_llm_id", "")
        target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        chat_text = "\n".join([
            f"[{m.get('role', 'unknown')}]: {m.get('content') or m.get('message') or ''}"
            for m in req.history[-8:]
        ])

        prompt = f"""
        你是一个严谨的数据资产管理员。请阅读以下用户与AI的最近对话记录：
        {chat_text}
        
        【提取任务与原则，请严格遵守】：
        1. 跨轮次指代解析：如果对话中 AI 提问了“什么是 X”，用户在下一轮回答“是指 Y”或纯粹的解释，你必须结合上下文，完整提取出“X 的定义是 Y”。绝不能忽略跨气泡的解释！
        2. 独立分离：如果对话中出现了多个不相关的概念（例如分别解释了“高销月”和“低销月”），【必须】将它们拆分为独立的规则实体，绝不能合并成一句话！
        3. 忽略闲聊：只提取明确的业务规则、指标口径或术语定义。
        4. 实体强绑定 (Entity Binding)：如果用户定义的术语是一个通用形容词（如“高销量”、“优质”、“活跃”、“大客户”），你【必须】结合上下文，找出这个形容词修饰的【具体业务对象（实体）】。例如：绝不能只提取“高销量的定义是大于200”，必须提取为“【流派】的高销量定义是大于200”。规则的 `rule_name` 必须包含该实体名（如“流派高销量定义”）。

        【输出格式】：
        你必须且只能输出一个合法的 JSON 数组，每个对象代表一条独立的规则，包含 `rule_name` 和 `rule_content` 两个字段。
        例如：
        [
            {{"rule_name": "高销月定义", "rule_content": "平均销量超过6的月份"}},
            {{"rule_name": "低销月定义", "rule_content": "平均销量小于等于3的月份"}}
        ]
        如果没有找到明确的定义，或者信息太模糊，请严格输出空数组：[]。
        不要包含任何 markdown 代码块标记 (如 ```json)，不要输出其他废话。
        """

        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1 
        )

        result_text = response.choices[0].message.content.strip()
        json_match = re.search(r'\[.*\]', result_text, re.DOTALL)
        if not json_match:
            raise HTTPException(status_code=400, detail="未在当前上下文中探测到明确的业务术语定义，或 AI 输出格式异常。")

        rules_list = json.loads(json_match.group())
        
        if not rules_list:
            raise HTTPException(status_code=400, detail="未在当前上下文中探测到明确的业务术语定义，或对话已超出记忆范围。")
            
        added_rules = []
        for rule in rules_list:
            rule_name = rule.get("rule_name", "业务规则")
            rule_content = rule.get("rule_content", "")
            
            # 强制使用 Token 里的真实 username 拼装规则前缀
            prefix = f"[USER:{username}]" if req.scope == "personal" else "[GLOBAL]"
            rule_text = f"{prefix} {rule_name}: {rule_content}"

            app_state.get_vn(tenant_id).train(documentation=rule_text)
            added_rules.append(rule_text)

        return {
            "status": "success",
            "message": "提炼成功",
            "rules": added_rules
        }

    except HTTPException as he:
        raise he
    except json.JSONDecodeError:
        raise HTTPException(status_code=500, detail="AI 生成的规则格式解析失败，请重试。")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"提炼失败: {str(e)}")