"""
复杂问题多智能体管线
流程: 规划(Plan) → 拆解(Decompose) → 调度(Dispatch) → 执行(Execute) → 验证(Verify) → 汇总(Summarize)
"""
import json
import re
import time
import decimal
import concurrent.futures

from schemas.payloads import SubTaskResult
from routers.chat import (
    strip_sql_fence, enforce_sql_limit, review_sql_syntax_with_llm,
    get_token_count, SQL_EXECUTOR, run_sql_generation_pipeline,
)
from core.logging import get_logger

logger = get_logger()

PLANNER_PROMPT = """\
你是一个智能查询规划器。判断用户提问是否需要拆解为多个独立子查询。

【需要拆解为多步的判断标准】：
1. 问题中包含多个独立的数值指标（如同时问"总用户数"和"月活跃用户"）
2. 问题涉及多个不同维度的数据（如同时问"销售额按地区分布"和"用户数按年龄分布"）
3. 问题需要分步计算（如先定义"高价值用户"，再统计他们的消费偏好）
4. 问题明确问了多个用"和"、"以及"、"分别"等连接的不同主题

【不需要拆解的判断标准】：
1. 仅涉及单一指标，通过 GROUP BY 加维度即可完成
2. 简单的聚合或过滤查询
3. 单一表或简单 JOIN 可完成

历史上下文：
{context_str}

用户问题：{question}

输出严格 JSON 格式，不要包含任何其他文字：
{{"is_complex": true/false, "reason": "简短判断原因", "estimated_sub_queries": 数字}}
"""

DECOMPOSER_PROMPT = """\
你是一个任务分解专家。请将以下复杂问题拆解为多个独立子问题。

要求：
1. 每个子问题必须是一个完整、可以独立去数据库查询的请求
2. 子问题之间如果存在依赖关系（B 需要 A 的结果才能计算），请在 dependencies 中标注 A 的 id
3. 每个子问题给予简洁的业务标题
4. 无依赖的子问题应并列，以便并行执行
5. 拆解数量建议 2~4 个，不要过多

⚠️ 术语保真（最高优先级）：
- 子问题的 query 必须逐字保留用户原始问题中的业务术语（如"流失会员""高价值用户""复购率"等），严禁替换为近义词、自行扩展或创造新概念
- 如果业务规则中定义了某个术语（如"流失会员 = 超过180天未登录的用户"），请在 query 中引用该术语名称，不要用定义展开替代
- 严禁在子问题中引入原始问题和业务规则中都未出现的新术语或新概念
- title 字段也应与原始问题的用语保持一致

相关表结构参考：
{ddl}

已命中的业务规则与术语定义（非常重要！请在子问题中直接引用这些业务术语，而不要用模糊的日常用语）：
{matched_rules}

用户原始问题：
{question}

输出严格 JSON 数组，不要包含任何其他文字。其中 query 字段请用自然语言描述取数逻辑，不要出现 SQL：
[
  {{"id": 1, "query": "用自然语言描述子问题1的取数逻辑", "dependencies": [], "title": "业务标题1"}},
  {{"id": 2, "query": "用自然语言描述子问题2的取数逻辑", "dependencies": [], "title": "业务标题2"}},
  {{"id": 3, "query": "用自然语言描述子问题3的取数逻辑（依赖子问题1的结果）", "dependencies": [1], "title": "业务标题3"}}
]
"""

SUMMARIZER_PROMPT = """\
你是一个资深业务数据分析师。请将以下多个子查询结果汇总给用户。

用户原始提问：{original_question}

各子查询结果如下：
{sub_results_text}

请按以下结构输出：
1. **核心结论**：一句话总结最重要的发现
2. **详细分析**：逐项说明每个子结果的关键数据，用自然的业务语言（不要提SQL或技术细节）
3. **业务建议**：基于数据的 actionable 建议（可选）

注意：
- 如果某个子查询执行失败，请如实说明，不要编造数据
- 保持回答连贯，不要让用户感觉是多个独立答案的拼凑
- 使用 Markdown 格式
"""


class ComplexQueryEngine:
    """复杂问题多智能体管线引擎"""

    def __init__(self, tenant_vn, llm_client, llm_model, tenant_settings,
                 dialect, isolation_customer_id, tenant_id, username,
                 active_db_name, selected_llm_id,
                 sub_task_prompt_base=""):
        self.tenant_vn = tenant_vn
        self.client = llm_client
        self.model = llm_model
        self.settings = tenant_settings
        self.dialect = dialect
        self.isolation_customer_id = isolation_customer_id
        self.tenant_id = tenant_id
        self.username = username
        self.active_db_name = active_db_name
        self.selected_llm_id = selected_llm_id
        self.sub_task_prompt_base = sub_task_prompt_base

    # =========================================================
    #  LLM 辅助
    # =========================================================

    def _call_llm(self, prompt: str, temperature: float = 0.0) -> str:
        """调用 LLM 并返回原始响应文本"""
        try:
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            raise RuntimeError(f"LLM 调用失败: {str(e)}")

    # =========================================================
    #  ① 规划 (Plan)
    # =========================================================

    def plan(self, question: str, context_str: str = "") -> dict:
        """判断问题是否为复杂问题"""
        prompt = PLANNER_PROMPT.format(
            question=question,
            context_str=context_str or "无历史上下文",
        )
        try:
            raw = self._call_llm(prompt, 0.0)
            raw = raw.replace("```json", "").replace("```", "").strip()
            result = json.loads(raw)
            return {
                "is_complex": bool(result.get("is_complex", False)),
                "reason": str(result.get("reason", "")),
                "estimated_sub_queries": int(result.get("estimated_sub_queries", 1)),
            }
        except Exception as e:
            logger.warning(f"规划失败，降级为简单处理: {e}")
            return {"is_complex": False, "reason": f"规划异常: {str(e)}", "estimated_sub_queries": 1}

    # =========================================================
    #  ② 拆解 (Decompose)
    # =========================================================

    def decompose(self, question: str, context_str: str = "", ddl: str = "",
                  matched_rules_text: str = "") -> list:
        """将复杂问题拆解为子任务列表"""
        prompt = DECOMPOSER_PROMPT.format(
            question=question,
            context_str=context_str or "无历史上下文",
            ddl=ddl or "无可用表结构",
            matched_rules=matched_rules_text or "无预召回业务规则",
        )
        try:
            raw = self._call_llm(prompt, 0.0)
            raw = raw.replace("```json", "").replace("```", "").strip()
            array_match = re.search(r'\[.*\]', raw, re.DOTALL)
            if not array_match:
                raise ValueError("未找到 JSON 数组")
            sub_tasks = json.loads(array_match.group())
            if not sub_tasks or not isinstance(sub_tasks, list):
                raise ValueError("拆解结果为空或格式错误")
            return sub_tasks
        except Exception as e:
            logger.warning(f"拆解失败: {e}")
            return [{"id": 1, "query": question, "dependencies": [], "title": "综合查询"}]

    # =========================================================
    #  ③ 调度 (Dispatch) — 拓扑排序
    # =========================================================

    def dispatch(self, sub_tasks: list) -> list:
        """拓扑排序，返回按依赖分组的批次列表（每批可并行）"""
        n = len(sub_tasks)
        task_map = {t["id"]: t for t in sub_tasks}

        # 入度计算
        in_degree = {t["id"]: 0 for t in sub_tasks}
        for t in sub_tasks:
            for dep in t.get("dependencies", []):
                if dep in in_degree:
                    in_degree[t["id"]] += 1

        # Kahn 拓扑排序
        queue = [tid for tid, deg in in_degree.items() if deg == 0]
        sorted_ids = []
        temp_in_degree = dict(in_degree)

        while queue:
            queue.sort()
            tid = queue.pop(0)
            sorted_ids.append(tid)
            for t in sub_tasks:
                if tid in t.get("dependencies", []):
                    temp_in_degree[t["id"]] -= 1
                    if temp_in_degree[t["id"]] == 0:
                        queue.append(t["id"])

        # 按拓扑序分组为批次
        batch_of = {t["id"]: 0 for t in sub_tasks}
        for t in sorted(sub_tasks, key=lambda t: t["id"]):
            if not t.get("dependencies"):
                batch_of[t["id"]] = 0
            else:
                max_dep_batch = max(batch_of.get(dep, 0) for dep in t["dependencies"])
                batch_of[t["id"]] = max_dep_batch + 1

        batches = []
        for t in sorted(sub_tasks, key=lambda t: t["id"]):
            batch_idx = batch_of[t["id"]]
            while len(batches) <= batch_idx:
                batches.append([])
            batches[batch_idx].append(t)

        return batches

    # =========================================================
    #  ④ 执行 (Execute) — 单子任务
    # =========================================================

    def execute_single_sub_task(self, sub_task: dict) -> dict:
        """单个子任务：SQL 生成 → 审查 → 执行"""
        query = sub_task["query"]
        title = sub_task.get("title", "")
        start_time = time.time()

        # 为该子任务单独召回 DDL 和业务规则
        related_ddl = self.tenant_vn.get_related_ddl(query) or ""
        ddl_section = f"\n【当前任务涉及的表结构参考】\n{related_ddl}\n" if related_ddl else ""

        # 为子任务单独召回业务规则（非复用原始问题的规则）
        matched_rules_prompt = ""
        top_rules = []  # 保存原始规则列表，供前端展示
        try:
            rule_docs = self.tenant_vn.get_related_documentation(question=query) or []
            if rule_docs:
                top_rules = list(rule_docs[:3])
                rules_text = "\n".join([f"{i+1}. {d}" for i, d in enumerate(top_rules)])
                matched_rules_prompt = (
                    "\n【命中业务规则（Top 3，按子任务相关性重排，必须优先遵守）】\n"
                    f"{rules_text}\n"
                )
        except Exception as e:
            logger.warning(f"子任务 {sub_task['id']} 规则召回失败: {e}")

        task_prompt = f"""{ddl_section}
{matched_rules_prompt}
{self.sub_task_prompt_base}


子问题：{query}"""

        # ====== 调用共享 SQL 生成管线 ======
        pipeline_result = run_sql_generation_pipeline(
            question=query,
            full_prompt=task_prompt,
            tenant_vn=self.tenant_vn,
            llm_client=self.client,
            llm_model=self.model,
            dialect=self.dialect,
            isolation_customer_id=self.isolation_customer_id,
            temperature=0.1,
            max_rounds=2,
            max_limit=self.settings.get("max_limit", 500),
            timeout_sec=float(self.settings.get("timeout", 30)),
            enable_isolation_injection=False,  # Prompt 中已含隔离条件
            pre_generated_sql=None,
        )

        elapsed = time.time() - start_time
        thought_process = pipeline_result.get("thought_process", "")

        if pipeline_result["error"]:
            return {
                "id": sub_task["id"],
                "query": query,
                "title": title,
                "sql": pipeline_result["sql"],
                "data": [],
                "chart_suggestion": "text_only",
                "error": pipeline_result["error"],
                "elapsed_time": elapsed,
                "thought_process": thought_process,
                "sql_generation_prompt": task_prompt,
                "matched_rules": top_rules,
            }

        return {
            "id": sub_task["id"],
            "query": query,
            "title": title,
            "sql": pipeline_result["sql"],
            "data": pipeline_result["data"],
            "chart_suggestion": pipeline_result["chart_suggestion"],
            "error": None,
            "elapsed_time": elapsed,
            "thought_process": thought_process,
            "token_usage": {"user": 0, "ai": 0},
            "sql_generation_prompt": task_prompt,
            "matched_rules": top_rules,
        }

    # =========================================================
    #  ⑤ 验证 (Verify)
    # =========================================================

    def verify_and_retry(self, results: list) -> list:
        """验证结果，记录失败信息"""
        for r in results:
            if r.get("error"):
                logger.warning(f"子任务 {r['id']} 失败: {r['error']}")
        return results

    # =========================================================
    #  ⑥ 汇总 (Summarize)
    # =========================================================

    def summarize(self, original_question: str, sub_results: list) -> str:
        """合并所有子结果为一个连贯的业务分析回答"""
        lines = []
        for r in sub_results:
            title = r.get("title", f"子查询 {r['id']}")
            query = r.get("query", "")
            data = r.get("data", [])
            error = r.get("error")

            if error:
                lines.append(f"- **{title}**：查询失败 - {error}")
            else:
                data_summary = f"（返回 {len(data)} 条结果）" if data else "（无数据）"
                lines.append(f"- **{title}**：{query}{data_summary}")
                if data and len(data) <= 10:
                    lines.append(f"  - 示例数据：{json.dumps(data[:3], ensure_ascii=False, default=str)}")

        sub_results_text = "\n".join(lines)
        prompt = SUMMARIZER_PROMPT.format(
            original_question=original_question,
            sub_results_text=sub_results_text,
        )

        try:
            return self._call_llm(prompt, 0.3)
        except Exception as e:
            parts = [
                f"## 综合分析",
                f"针对您的问题「{original_question}」，以下是各维度数据：\n",
            ]
            for r in sub_results:
                if r.get("error"):
                    parts.append(f"### {r['title']}\n查询失败：{r['error']}\n")
                else:
                    parts.append(f"### {r['title']}\n{r.get('query', '')}\n")
                    if r.get("data"):
                        parts.append(f"共找到 {len(r['data'])} 条记录。\n")
                    else:
                        parts.append("暂无数据。\n")
            return "\n\n".join(parts)

    # =========================================================
    #  深度思考生成（聚合各子任务的 <think> 内容，与简单问题格式一致）
    # =========================================================

    def _generate_thought_process(self, question: str, plan_reason: str,
                                   sub_tasks: list, all_results: list) -> str:
        """直接聚合各子任务的 <think> 内容，不发起额外 LLM 调用，保持与简单问题一致的格式"""
        parts = []

        # 1. 业务意图：汇总规划理由 + 各子任务 LLM 对术语的理解
        intent_lines = [f"用户提问：「{question}」", plan_reason, ""]
        for r in all_results:
            tp = (r.get("thought_process") or "").strip()
            if tp:
                # 从子任务的 <think> 内容中提取"1. 业务意图"段
                m = re.search(
                    r'1\.\s*业务意图[：:]\s*(.+?)(?=\n\s*2\.\s*取数步骤|\n\s*3\.\s*技术映射|\Z)',
                    tp, re.DOTALL,
                )
                if m:
                    sub_intent = m.group(1).strip()
                    if sub_intent:
                        title = r.get("title", "")
                        intent_lines.append(f"【{title}】{sub_intent}")
        parts.append("1. 业务意图：\n" + "\n".join(intent_lines))

        # 2. 取数步骤（汇总各子任务的白话描述）
        step_lines = []
        for r in all_results:
            title = r.get("title", "")
            query = r.get("query", "")
            error = r.get("error")
            data = r.get("data", [])
            data_count = len(data) if data else 0
            if error:
                step_lines.append(f"- {title}：查询失败 - {error}")
            else:
                step_lines.append(f"- {title}：{query}（返回 {data_count} 条）")
        parts.append("2. 取数步骤：\n" + "\n".join(step_lines))

        # 3. 技术映射（各子任务 SQL + 关键逻辑）
        tech_lines = []
        for i, r in enumerate(all_results, 1):
            title = r.get("title", f"子查询 {i}")
            sql = r.get("sql", "") or ""
            error = r.get("error")
            if error:
                tech_lines.append(f"{i}) {title}：执行失败 - {error}")
            else:
                indented_sql = sql.strip().replace("\n", "\n   ")
                tech_lines.append(f"{i}) {title}：\n   实现SQL：{indented_sql}")
        parts.append("3. 技术映射：\n" + "\n".join(tech_lines))

        return "\n\n".join(parts)

    # =========================================================
    #  完整管线
    # =========================================================

    def run(self, question: str, context_str: str = "", ddl: str = "",
            matched_rules_text: str = "", on_progress=None) -> dict:
        """执行完整的多智能体管线。on_progress(stage, msg) 用于 SSE 进度推送。"""
        pipeline_start = time.time()
        _p = on_progress or (lambda s, m: None)

        # ① 规划
        logger.info("[Complex] ① 规划阶段: 分析问题复杂度")
        _p("planning", "正在分析问题结构，判断是否需要拆解…")
        plan_result = self.plan(question, context_str)

        if not plan_result["is_complex"]:
            logger.info(f"问题为简单问题，降级: {plan_result['reason']}")
            return {"mode": "simple"}

        logger.info(f"问题被判定为复杂: {plan_result['reason']}")
        estimated = plan_result.get("estimated_sub_queries", 0)
        _p("planned", f"判定为复杂问题（预计拆解为 {estimated} 个子查询）")

        # ② 拆解
        logger.info("[Complex] ② 拆解阶段: 将问题分解为子任务")
        _p("decomposing", "正在将问题拆解为独立子查询…")
        sub_tasks = self.decompose(question, context_str, ddl, matched_rules_text)
        logger.info(f"拆解为 {len(sub_tasks)} 个子任务")
        _p("decomposed", f"已拆解为 {len(sub_tasks)} 个子任务：{', '.join(t['title'] for t in sub_tasks)}")

        # ③ 调度
        logger.info("[Complex] ③ 调度阶段: 拓扑排序")
        batches = self.dispatch(sub_tasks)
        batch_desc = [[t["title"] for t in b] for b in batches]
        logger.info(f"调度为 {len(batches)} 个批次: {batch_desc}")

        # ④ 执行（按批次，同批次并行）
        logger.info("[Complex] ④ 执行阶段")
        completed = {}

        for batch_idx, batch in enumerate(batches):
            batch_titles = [t["title"] for t in batch]
            logger.info(f"  批次 {batch_idx + 1}/{len(batches)} 开始")
            _p("executing", f"正在执行批次 {batch_idx + 1}/{len(batches)}：{', '.join(batch_titles)}")

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(batch)) as executor:
                fut_map = {executor.submit(self.execute_single_sub_task, t): t for t in batch}
                for future in concurrent.futures.as_completed(fut_map):
                    result = future.result()
                    completed[result["id"]] = result
                    sub_title = result.get("title", "")
                    if result.get("error"):
                        _p("subtask_done", f"子任务「{sub_title}」执行失败：{result['error']}")
                    else:
                        _p("subtask_done", f"子任务「{sub_title}」执行完成")

        all_results = [completed[t["id"]] for t in sub_tasks]

        # ⑤ 验证
        logger.info("[Complex] ⑤ 验证阶段")
        self.verify_and_retry(all_results)

        # ⑥ 构建深度思考
        logger.info("[Complex] ⑥ 构建深度思考报告")
        _p("summarizing", "正在汇总深度思考报告…")
        thought_process = self._generate_thought_process(
            question=question,
            plan_reason=plan_result["reason"],
            sub_tasks=sub_tasks,
            all_results=all_results,
        )

        total_elapsed = time.time() - pipeline_start
        logger.info(f"管线完成，总耗时 {total_elapsed:.2f}s")
        _p("complex_done", f"复杂分析完成（总耗时 {total_elapsed:.1f}s）")

        return {
            "mode": "complex",
            "thought_process": thought_process,
            "sub_results": [SubTaskResult(**r) for r in all_results],
            "total_elapsed_time": round(total_elapsed, 4),
            "plan_reason": plan_result["reason"],
        }
