import re, json, random, os
from fastapi import APIRouter, HTTPException
from schemas.payloads import AskRequest, RunSQLRequest, AnalyzeRequest, RefreshSuggestionsRequest, ExtractRuleRequest
from core.state import app_state
from core.config import DATA_DIR
import concurrent.futures
import time
from pydantic import BaseModel
from openai import OpenAI

router = APIRouter()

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
def ask_database(request: AskRequest):
    try:
        # ===================================================================
        # 物理隔离，为当前请求动态挂载专属大模型节点
        from core.config import SYSTEM_SETTINGS_TABLE
        saved_llms = SYSTEM_SETTINGS_TABLE.get("saved_llms", [])

        # 优先用用户前端传过来的专属 llm_id，如果没有，用系统默认的
        target_llm = next((llm for llm in saved_llms if llm["id"] == request.llm_id), None)
        if not target_llm:
            default_id = SYSTEM_SETTINGS_TABLE.get("default_llm_id", "")
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        if not target_llm:
            raise HTTPException(status_code=400, detail="系统未配置可用大模型，请联系管理员。")

        from openai import OpenAI
        new_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])

        # 动态重置当前 Vanna 实例的 AI 大脑
        app_state.vn.client = new_client
        app_state.client = new_client

        app_state.vn.model = target_llm["model"]
        app_state.vn.config['model'] = target_llm["model"]
        # ===================================================================

        context_lines = []
        for m in request.history[-app_state.settings["context_len"]:]:
            if m.get('role') == 'user':
                context_lines.append(f"用户提问: {m.get('content', '')}")
            elif m.get('role') == 'system' and m.get('sql'):
                context_lines.append(f"AI上一次生成的SQL: {m.get('sql')}")

        context_str = "【历史对话上下文】\n" + "\n".join(context_lines) + "\n================\n" if context_lines else ""
        clarify_instruction = """
        【严格业务术语拦截指令】：
        请仔细检查用户的提问中是否包含尚未明确定义的业务术语（例如：“活跃用户”、“高客单价”、“流失客户”、“复购”等）。
        如果表结构注释或历史上下文中【没有】明确该术语的计算逻辑，严禁凭空猜测并生成 SQL！
        你必须停止生成 SQL，并直接回复一段纯文本，严格以 "CLARIFY:" 开头，向用户反问该术语的定义。
        例如："CLARIFY: 请问您对【活跃用户】的定义是什么？是指近30天有登录记录，还是有交易记录？"
        """

        final_query = f"{context_str}\n{clarify_instruction}\n\n基于上述信息，请回答当前最新问题: {request.query}"

        print(f"[LLM调用参数] model={app_state.CURRENT_LLM_MODEL}")
        print(
            f"[LLM客户端配置] base_url={app_state.client.base_url if hasattr(app_state.client, 'base_url') else '未配置'}")
        raw_sql = app_state.vn.generate_sql(question=final_query, allow_llm_to_see_data=True)
        if raw_sql.strip().startswith("CLARIFY:"):
            return {"message": raw_sql.replace("CLARIFY:", "").strip(), "sql": None, "data": [], "chart_suggestion": None, "suggestions": []}
            
        clean_sql = re.sub(r'```sql\n?|```', '', raw_sql, flags=re.IGNORECASE).strip()
        # 如果大模型报错（没有 SELECT/WITH，或者包含中文说明），直接作为文本返回
        if not re.match(r'^(SELECT|WITH)\b', clean_sql, re.IGNORECASE) or "无法生成" in clean_sql or "抱歉" in clean_sql:
            return {
                "title": "AI 缺少判断依据", 
                "message": clean_sql, # 把大模型的输出直接显示给用户看
                "sql": None, 
                "data": [], 
                "chart_suggestion": None, 
                "suggestions": []
            }
        if not app_state.vn.is_sql_safe(clean_sql): 
            return {"message": clean_sql, "sql": None, "data": [], "chart_suggestion": None, "suggestions": []}
            
        try:
            safe_sql = enforce_sql_limit(clean_sql, max_limit=app_state.settings["max_limit"])
            timeout_sec = float(app_state.settings.get("timeout", 30)) # 获取前端配置的超时秒数
            # 使用单线程池将数据库查询包装起来，赋予它“可超时”的属性

            print(f"[安全引擎] 准备连接数据库，当前设定的物理熔断阈值: {timeout_sec} 秒")
            print(f"[执行 SQL] {safe_sql}")

            start_time = time.time()

            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            future = executor.submit(app_state.vn.run_sql, safe_sql)

            try:
                # 设定闹钟，如果规定时间内没出结果，立刻引发 TimeoutError
                df = future.result(timeout=timeout_sec)
                # 正常跑完，和平关闭线程池
                executor.shutdown(wait=False)

                elapsed_time = time.time() - start_time
                print(f"[性能探针] SQL 执行完毕，实际底层耗时: {elapsed_time:.4f} 秒")

            except concurrent.futures.TimeoutError:
                # 发生超时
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

        # 设置默认值，防止 LLM 解析失败时兜底
        message = f"为您找到 {len(json_data)} 条数据分析结果："
        suggestions = []
        title = "数据洞察"
        chart_suggestion = 'table' # 默认改为不画图的表格模式
        actual_model = target_llm["model"]
        real_prompt_tokens = 0

        try:
            # 强制告知总数 + 赋予图表判断权
            llm_prompt = f"""
            用户问题：{request.query} 
            SQL执行结果：数据库真实返回了【共 {len(json_data)} 条】数据！
            前3条数据样本：{json_data[:3]}
            
            请严格按JSON格式输出以下字段：
            {{
                "title": "概括性标题(限10字内)", 
                "message": "一句话回答用户(必须准确包含数据总量 {len(json_data)} 条，绝不能捏造数量)", 
                "chart": "建议的渲染模式",
                "suggestions": ["追问1", "追问2"]
            }}
            
            【chart字段严格赋值规则】：
            1. 仅限以下可选值：table, bar, line, pie
            2. 如果用户明确要求画图（如：走势、分布、对比、图表），请选择最合适的图形(bar/line/pie)。
            3. 如果用户只是查询明细、名单、ID列表，或者数据没有进行 Group By 统计聚合，毫无绘图意义，【强制】输出 table。
            4. 如果数据总量只有 1 条，【强制】输出 table。
            """
            
            response = app_state.client.chat.completions.create(
                model=target_llm["model"],
                messages=[{"role": "user", "content": llm_prompt}],
                temperature=app_state.settings["temperature"]
            )

            real_prompt_tokens = response.usage.prompt_tokens
            print(f"[Token 探针] 本次发送上下文真实消耗: {real_prompt_tokens} Tokens")

            actual_model = response.model
            
            # 使用正则安全提取 JSON
            json_str = re.search(r'\{.*\}', response.choices[0].message.content, re.DOTALL)
            if json_str:
                res_dict = json.loads(json_str.group())
                message = res_dict.get("message", message)
                suggestions = res_dict.get("suggestions", [])
                title = res_dict.get("title", title)
                
                # 获取大模型判定的图表类型，如果它乱回答就兜底为 table
                parsed_chart = res_dict.get("chart", "table").lower()
                chart_suggestion = parsed_chart if parsed_chart in ['bar', 'line', 'pie', 'table'] else 'table'

        except Exception as e: 
            real_prompt_tokens = 0
            print("AI生成总结和图表建议失败:", str(e)) # 失败不阻断，走默认兜底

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
def run_sql_direct(request: RunSQLRequest):
    try:
        if not app_state.vn.is_sql_safe(request.sql):
            raise HTTPException(status_code=400, detail="禁止执行包含修改或删除指令的 SQL。")
        df = app_state.vn.run_sql(request.sql)
        df = df.replace({float('nan'): None})
        json_data = df.to_dict(orient='records')
        chart_suggestion = 'text_only' if len(df) == 1 and len(df.columns) == 1 else 'bar'
        return {"data": json_data, "chart_suggestion": chart_suggestion}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SQL 执行报错: {str(e)}")

@router.post("/api/analyze")
def analyze_data(req: AnalyzeRequest):
    from core.config import SYSTEM_SETTINGS_TABLE
    saved_llms = SYSTEM_SETTINGS_TABLE.get("saved_llms", [])
    default_id = SYSTEM_SETTINGS_TABLE.get("default_llm_id", "")
    target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
    if not target_llm:
        target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
    try:
        prompt = f"""你是一个资深的数据商业分析师。\n提问："{req.query}"\n数据：{json.dumps(req.data, ensure_ascii=False)}\n请写一段专业、深度的业务洞察报告。"""
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        analyze_temp = app_state.settings.get("temperature_analyze", 0.2)
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=analyze_temp)
        return {"insight": response.choices[0].message.content}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"洞察失败: {str(e)}")

@router.get("/api/suggestions")
def get_dynamic_suggestions(llm_id: str = None):
    from core.config import SYSTEM_SETTINGS_TABLE
    saved_llms = SYSTEM_SETTINGS_TABLE.get("saved_llms", [])
    default_id = SYSTEM_SETTINGS_TABLE.get("default_llm_id", "")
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
        if not app_state.ACTIVE_DB_NAME:
            return default_suggestions

        safe_db_name = app_state.ACTIVE_DB_NAME.replace(":", "_").replace(" ", "").replace(".", "_").replace("-", "_")
        cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{safe_db_name}.json")
        
        # 1. 查缓存（如果有，瞬间秒回，O(1) 召回）
        if os.path.exists(cache_file):
            with open(cache_file, "r", encoding="utf-8") as f: 
                cached_suggestions = json.load(f)
            if len(cached_suggestions) >= 4: 
                return random.sample(cached_suggestions, 4)
            elif len(cached_suggestions) > 0: 
                return cached_suggestions

        # 2. 如果没缓存（全新的数据库），检查是否配了大模型
        if not getattr(app_state, 'is_llm_configured', False):
            return default_suggestions

        # 3. 放弃依赖 training_data，主动嗅探当前库的真实表名
        schema_summary = ""
        try:
            # 尝试 MySQL / PostgreSQL
            df_schema = app_state.vn.run_sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20")
            schema_summary = df_schema.to_string()
        except Exception:
            try:
                # 尝试 SQLite
                df_schema = app_state.vn.run_sql("SELECT name FROM sqlite_master WHERE type='table' LIMIT 20")
                schema_summary = df_schema.to_string()
            except Exception:
                schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        # 4. 请求大模型现场出题
        prompt = f"你是一个资深数据分析师。表结构：\n{schema_summary}\n请推测12个业务问题，输出严格的JSON数组。要求：包含 icon, title, desc 三个字段，其中 icon 必须是 1个 Emoji 表情符号（严禁使用英文单词）。desc只能是一个能被转化成sql的问题，比如不能同时问销售额和订单数，可以问一些能够被绘制成图表的多值统计量。"
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = app_state.settings.get("temperature_suggest", 0.8)
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}], 
            temperature=suggest_temp
        )
        json_str = re.search(r'\[.*\]', response.choices[0].message.content, re.DOTALL)
        
        # 5. 写入缓存并返回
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
async def refresh_suggestions(req: RefreshSuggestionsRequest):
    try:
        from core.config import SYSTEM_SETTINGS_TABLE
        saved_llms = SYSTEM_SETTINGS_TABLE.get("saved_llms", [])
        default_id = SYSTEM_SETTINGS_TABLE.get("default_llm_id", "")
        target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)
            
        current_db = app_state.ACTIVE_DB_NAME
        if not current_db:
            raise HTTPException(status_code=400, detail="未连接任何数据库")

        print(f"🚀 正在强制请求大模型为 {current_db} 重新生成推荐问题...")
        
        # 优先读取“数据资产管家”中已挂载的表结构 (DDL)
        schema_summary = ""
        try:
            training_data = app_state.vn.get_training_data()
            if not training_data.empty:
                ddl_df = training_data[training_data['training_data_type'] == 'ddl']
                if not ddl_df.empty:
                    # 只提取管理员精准挂载的表结构发给大模型
                    schema_summary = "\n".join(ddl_df['content'].tolist())[:4000]
                    print("✅ 探测到管理员已挂载精准资产，将基于已挂载的表生成推荐问题！")
        except Exception:
            pass

        # 如果没有挂载任何数据资产，执行底层的全局全库嗅探 (回退机制)
        if not schema_summary:
            print("⚠️ 未探测到挂载资产，执行全局底层嗅探...")
            try:
                df_schema = app_state.vn.run_sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema = DATABASE() AND TABLE_TYPE = 'BASE TABLE' LIMIT 20")
                schema_summary = df_schema.to_string()
            except Exception:
                try:
                    df_schema = app_state.vn.run_sql("SELECT name FROM sqlite_master WHERE type='table' LIMIT 20")
                    schema_summary = df_schema.to_string()
                except Exception:
                    schema_summary = "无法读取底层表名。请基于通用的企业商业、销售或运营管理场景，盲猜并生成常见的分析问题。"

        prompt = f"你是一个资深数据分析师。表结构：\n{schema_summary}\n请推测12个业务问题，输出严格的JSON数组。要求：包含 icon, title, desc 三个字段，其中 icon 必须是 1个 Emoji 表情符号（严禁使用英文单词）。desc只能是一个能被转化成sql的问题，比如不能同时问销售额和订单数，可以问一些能够被绘制成图表的多值统计量。"
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        suggest_temp = app_state.settings.get("temperature_suggest", 0.8)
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
        cache_file = os.path.join(DATA_DIR, f"suggestions_cache_{safe_db_name}.json")
        
        # 写入物理硬盘，确保新窗口能读到！
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(questions_list, f, ensure_ascii=False, indent=2)
            
        # 洗牌并返回给当前页面 4 个
        import random
        return {"status": "success", "data": random.sample(questions_list, min(4, len(questions_list)))}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重新生成推荐问题失败: {str(e)}")


@router.post("/api/extract_rule")
def extract_business_rule(req: ExtractRuleRequest):
    try:
        from core.config import SYSTEM_SETTINGS_TABLE
        saved_llms = SYSTEM_SETTINGS_TABLE.get("saved_llms", [])
        default_id = SYSTEM_SETTINGS_TABLE.get("default_llm_id", "")
        target_llm = next((llm for llm in saved_llms if llm["id"] == req.llm_id), None)
        if not target_llm:
            target_llm = next((llm for llm in saved_llms if llm["id"] == default_id), None)

        # 将最近的对话记录拼接成文本供 AI 阅读 (最多回溯 8 条防超载)
        chat_text = "\n".join([
            f"{m.get('role', 'unknown')}: {m.get('content') or m.get('message') or ''}"
            for m in req.history[-8:]
        ])

        prompt = f"""
        你是一个严谨的数据资产管理员。请阅读以下用户与AI的最近对话记录：
        {chat_text}
        
        任务：
        请判断用户是否在对话中明确了某个“业务规则”、“指标口径”或“术语定义”（例如用户解释了什么是活跃用户）。
        如果找到了，请将其提炼成一句【极其严谨的业务陈述句】（例如：“活跃用户的定义是：近30天内有登录记录的 user”）。
        如果没有找到明确的定义，或者信息太模糊，请严格仅回复四个字："无业务规则"。
        """
        from openai import OpenAI
        local_client = OpenAI(api_key=target_llm["api_key"], base_url=target_llm["base_url"])
        response = local_client.chat.completions.create(
            model=target_llm["model"],
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1 # 极低温度保证严谨
        )

        rule_text = response.choices[0].message.content.strip()

        # 拦截：如果 AI 觉得没有规则，或者超出了记忆范围
        if "无业务规则" in rule_text or not rule_text:
            raise HTTPException(status_code=400, detail="未在当前上下文中探测到明确的业务术语定义，或对话已超出记忆范围。")

        # 成功提炼！直接调用 Vanna 存入 doc 知识库
        app_state.vn.train(documentation=rule_text)

        return {"status": "success", "message": "提炼成功", "rule": rule_text}
    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"提炼失败: {str(e)}")