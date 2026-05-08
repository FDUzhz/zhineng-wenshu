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

相关表结构参考：
{ddl}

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
                 active_db_name, selected_llm_id):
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
            print(f"[Complex Planner] 规划失败，降级为简单处理: {e}")
            return {"is_complex": False, "reason": f"规划异常: {str(e)}", "estimated_sub_queries": 1}

    # =========================================================
    #  ② 拆解 (Decompose)
    # =========================================================

    def decompose(self, question: str, context_str: str = "", ddl: str = "") -> list:
        """将复杂问题拆解为子任务列表"""
        prompt = DECOMPOSER_PROMPT.format(
            question=question,
            context_str=context_str or "无历史上下文",
            ddl=ddl or "无可用表结构",
        )
        try:
            raw = self._call_llm(prompt, 0.1)
            raw = raw.replace("```json", "").replace("```", "").strip()
            array_match = re.search(r'\[.*\]', raw, re.DOTALL)
            if not array_match:
                raise ValueError("未找到 JSON 数组")
            sub_tasks = json.loads(array_match.group())
            if not sub_tasks or not isinstance(sub_tasks, list):
                raise ValueError("拆解结果为空或格式错误")
            return sub_tasks
        except Exception as e:
            print(f"[Complex Decomposer] 拆解失败: {e}")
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

        # 构建方言规则
        dialect_rule = ""
        if self.dialect == "mysql":
            dialect_rule = """
- 【MySQL 5.7 限制】：绝对禁止使用 CTE (WITH 语句) 以及窗口函数。
"""
        elif self.dialect == "clickhouse":
            dialect_rule = """
- 【ClickHouse 语法】：使用 subtractDays 替代 DATE_SUB，使用 dateDiff 替代 DATEDIFF。
"""

        isolation_prompt = ""
        if self.isolation_customer_id:
            isolation_prompt = f"""
【数据隔离】必须添加条件：CustomerId = '{self.isolation_customer_id}'
"""

        related_ddl = self.tenant_vn.get_related_ddl(query) or ""
        ddl_section = f"\n【相关表结构】\n{related_ddl}\n" if related_ddl else ""

        task_prompt = f"""{ddl_section}{dialect_rule}{isolation_prompt}

请生成可直接执行的 SQL 用于查询。
子问题：{query}

要求：
1. 输出标准 SQL，不要包含思考过程
2. 不要使用多余的解释文字
3. 如果无法生成，请输出 SELECT 'ERROR: 原因'
"""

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
        }

    # =========================================================
    #  ⑤ 验证 (Verify)
    # =========================================================

    def verify_and_retry(self, results: list) -> list:
        """验证结果，记录失败信息"""
        for r in results:
            if r.get("error"):
                print(f"[Complex Verifier] 子任务 {r['id']} 失败: {r['error']}")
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
    #  深度思考生成（LLM 驱动）
    # =========================================================

    THOUGHT_PROCESS_PROMPT = """\
你是一个智能数据分析助手。请根据以下信息生成深度思考报告。

用户提问：{question}

规划分析：{plan_reason}

子任务执行情况：
{sub_tasks_text}

请生成以下三部分内容，严格按照下面的格式输出，不要使用 Markdown 标记符号（不要用 ##、**、``` 等）：

[一、业务意图]
分析用户提问的业务背景和真实意图。如果问题涉及专有名词或业务术语（如"异常查询"、"流失会员"、"新增会员"等），请结合实际业务场景解释这些术语的含义以及大模型如何理解它们。不要只重复子任务的标题。

[二、取数步骤]
用通俗易懂的业务语言描述取数过程。让不懂技术的业务人员也能看懂每个步骤做了什么。不要出现任何 SQL、表名、字段名、变量名等技术词汇。

[三、技术映射]
针对每一个子任务，说明其技术实现逻辑：用到了什么表、通过什么字段关联、使用了什么过滤条件、采用了什么聚合方式。附上对应的 SQL 代码，并解释每段 SQL 的关键逻辑。
"""

    def _generate_thought_process(self, question: str, plan_reason: str,
                                   sub_tasks: list, all_results: list) -> str:
        """用 LLM 生成三段式深度思考"""
        sub_tasks_text = ""
        for r in all_results:
            title = r.get("title", "")
            query = r.get("query", "")
            sql = r.get("sql", "") or ""
            error = r.get("error")
            data = r.get("data", [])
            data_count = len(data) if data else 0
            if error:
                sub_tasks_text += f"- [{title}] 查询失败：{error}\n"
            else:
                sub_tasks_text += f"- [{title}] 查询逻辑：{query} | 返回 {data_count} 条结果 | SQL：{sql}\n"

        prompt = self.THOUGHT_PROCESS_PROMPT.format(
            question=question,
            plan_reason=plan_reason,
            sub_tasks_text=sub_tasks_text,
        )
        try:
            raw = self._call_llm(prompt, temperature=0.2)
            # 确保三段式标题格式统一
            for section in ["一、业务意图", "二、取数步骤", "三、技术映射"]:
                if section not in raw:
                    raw = raw.replace(f"### {section}", f"[{section}]")
                    raw = raw.replace(f"## {section}", f"[{section}]")
                    raw = raw.replace(f"# {section}", f"[{section}]")
            return raw.strip()
        except Exception as e:
            print(f"[Complex] 深度思考生成失败，使用程序化兜底: {e}")
            # 程序化兜底
            lines = [f"[一、业务意图]\n{plan_reason}"]
            step_lines = []
            tech_lines = []
            for i, r in enumerate(all_results, 1):
                title = r.get("title", f"子查询 {i}")
                query = r.get("query", "")
                sql = r.get("sql", "") or ""
                error = r.get("error")
                if error:
                    step_lines.append(f"{i}) {title}：查询失败 - {error}")
                    tech_lines.append(f"{i}) {title}：执行失败 - {error}")
                else:
                    step_lines.append(f"{i}) {title}：{query}")
                    indented_sql = sql.strip().replace("\n", "\n   ")
                    tech_lines.append(f"{i}) {title}：{query}\n   实现SQL：{indented_sql}")
            lines.append("[二、取数步骤]\n" + "\n".join(step_lines))
            lines.append("[三、技术映射]\n" + "\n".join(tech_lines))
            return "\n\n".join(lines)

    # =========================================================
    #  完整管线
    # =========================================================

    def run(self, question: str, context_str: str = "", ddl: str = "") -> dict:
        """执行完整的多智能体管线"""
        pipeline_start = time.time()

        # ① 规划
        print("[Complex] ① 规划阶段: 分析问题复杂度")
        plan_result = self.plan(question, context_str)

        if not plan_result["is_complex"]:
            print(f"[Complex] 问题为简单问题，降级: {plan_result['reason']}")
            return {"mode": "simple"}

        print(f"[Complex] 问题被判定为复杂: {plan_result['reason']}")

        # ② 拆解
        print("[Complex] ② 拆解阶段: 将问题分解为子任务")
        sub_tasks = self.decompose(question, context_str, ddl)
        print(f"[Complex] 拆解为 {len(sub_tasks)} 个子任务")

        # ③ 调度
        print("[Complex] ③ 调度阶段: 拓扑排序")
        batches = self.dispatch(sub_tasks)
        batch_desc = [[t["title"] for t in b] for b in batches]
        print(f"[Complex] 调度为 {len(batches)} 个批次: {batch_desc}")

        # ④ 执行（按批次，同批次并行）
        print("[Complex] ④ 执行阶段")
        completed = {}

        for batch_idx, batch in enumerate(batches):
            print(f"[Complex]   批次 {batch_idx + 1}/{len(batches)} 开始")

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(batch)) as executor:
                fut_map = {executor.submit(self.execute_single_sub_task, t): t for t in batch}
                for future in concurrent.futures.as_completed(fut_map):
                    result = future.result()
                    completed[result["id"]] = result

        all_results = [completed[t["id"]] for t in sub_tasks]

        # ⑤ 验证
        print("[Complex] ⑤ 验证阶段")
        self.verify_and_retry(all_results)

        # ⑥ 构建深度思考（LLM 驱动三段式：业务意图 → 取数步骤 → 技术映射）
        print("[Complex] ⑥ 构建深度思考报告")
        thought_process = self._generate_thought_process(
            question=question,
            plan_reason=plan_result["reason"],
            sub_tasks=sub_tasks,
            all_results=all_results,
        )

        total_elapsed = time.time() - pipeline_start
        print(f"[Complex] 管线完成，总耗时 {total_elapsed:.2f}s")

        return {
            "mode": "complex",
            "thought_process": thought_process,
            "sub_results": [SubTaskResult(**r) for r in all_results],
            "total_elapsed_time": round(total_elapsed, 4),
            "plan_reason": plan_result["reason"],
        }
