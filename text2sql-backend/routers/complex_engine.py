"""
复杂问题多智能体管线引擎。

将用户提出的复杂数据查询问题拆解为多个独立的子任务，
通过规划(Plan) → 拆解(Decompose) → 调度(Dispatch) → 执行(Execute)
→ 验证(Verify) → 汇总(Summarize) 六阶段管线协作完成查询。

核心设计：
- 规划阶段由 LLM 判断问题是否为复杂问题（需拆解）
- 拆解阶段强调"原样截取"用户问题，禁止术语改写
- 调度阶段使用 Kahn 拓扑排序对子任务分组并行
- 执行阶段复用 services.sql_generation 的共享 SQL 管线
- 汇总阶段由 LLM 将各子结果合并为连贯的业务分析报告
"""

import json
import re
import time
import decimal
import threading
import concurrent.futures

from schemas.payloads import SubTaskResult
from services.sql_generation import (
    run_sql_generation_pipeline,
    ENABLE_RULE_STRICT_TABLE_CHECK, extract_rule_table_constraints,
    extract_rule_referenced_tables,
    add_token_usage, extract_llm_token_usage, new_token_usage,
    build_business_logic_plan, build_result_verification,
    create_chat_completion_with_wall_timeout,
)
from services.rag_retriever import (
    hybrid_retrieve_ddl,
    _load_ddl_docs_from_training_data,
    _load_keyword_docs_from_training_data,
    _filter_rule_docs_by_scope,
    build_matched_rules_prompt,
    extract_table_names_from_ddl,
    hybrid_retrieve_rule_docs,
    retrieve_related_ddl_multi_intent,
)
from core.logging import get_logger
from core.config import get_default_tenant_settings
from services.sql_execution import ExecutionCancelledError

logger = get_logger()

# ==========================================================================
# 零成本复杂度预筛
# ==========================================================================

# 明显"多主题并列"的连接词：命中即视为可能复杂，宁可多付一次拆解调用也不要漏判。
_SIMPLE_BLOCKING_CONNECTOR_RE = re.compile(
    r"同时|分别|以及|并且|还有|；|;|\band\b|\bor\b",
    re.IGNORECASE,
)
# 独立指标词：一个问题里出现 ≥2 个才认为可能复杂，单指标问题是典型的简单查询。
_SIMPLE_METRIC_RE = re.compile(
    r"多少|数量|次数|人数|金额|总额|占比|比例|分布|活跃|复购|流失|增长|TOP\d+|前\d+名",
    re.IGNORECASE,
)


def heuristic_is_simple(question: str) -> bool:
    """零成本判断问题是否大概率是单条查询（简单问题）。

    仅用于在调用 planner/decomposer LLM 之前，把明显简单的问题挡在复杂管线外，
    从而省掉一次无谓的 LLM 调用。刻意保守：
    - 只要出现任何"可能复杂"的结构信号就返回 False（交给 decompose 权威判定）；
    - 宁可误判为复杂（多付一次 LLM），也不要漏判真正的复杂问题。

    Returns:
        True  → 问题明显是单条查询，可跳过复杂管线；False → 交由拆解阶段判定。
    """
    q = (question or "").strip().strip("？?。. \t")
    if not q:
        return False
    if "、" in q or _SIMPLE_BLOCKING_CONNECTOR_RE.search(q):
        return False
    if len(_SIMPLE_METRIC_RE.findall(q)) >= 2:
        return False
    return True


# ==========================================================================
# 多流向子任务兜底拆分（防止单条超长 UNION SQL 导致 LLM 生成超时）
# ==========================================================================

# 常见的独立"流向/业务动作"指标词。一个子任务里并列 ≥2 个不同流向，
# 意味着它需要多分支 UNION/CASE 才能一次算完——这正是 LLM 单次生成超时的元凶。
_FLOW_METRIC_RE = re.compile(r"入库|出库|调入|调出|退入|退出|退货|退换|盘盈|盘亏")
# 只有被这些连接符分隔的流向才算"连续枚举"，才可安全地按单个流向拆分。
# 允许空串（相邻流向如"调入调出"）和前一流向的度量词（如"入库量和出库量"中的"量"）。
_FLOW_SEPARATOR_RE = re.compile(r"^(?:数量|次数|货量|货数|库存量|库存数|金额|总额|数|量|额|、|，|,|和|及|与|以及|\s)*$")
# 流向枚举后面的度量后缀（如"数量""货量""金额"），拆分时保留给每个子查询。
_FLOW_MEASURE_SUFFIX_RE = re.compile(r"^(数量|次数|货量|货数|库存量|库存数|金额|总额|数|量|额)")


def split_multi_flow_subtasks(sub_tasks: list) -> list:
    """把并列多个流向指标的子任务按每个流向拆成独立子任务。

    仅处理"连续枚举"模式（如"入库、出库、调入、调出"），中间含其它语义内容的
    分句不做确定性拆分（交给拆解/修复路径）。拆出的子任务相互独立、可并行执行。

    Returns:
        新任务列表；无多流向子任务时原样返回。
    """
    if not sub_tasks:
        return sub_tasks
    next_id = max((int(t.get("id") or 0) for t in sub_tasks), default=0)
    out: list = []
    for task in sub_tasks:
        query = str(task.get("query") or "").strip()
        matches = list(_FLOW_METRIC_RE.finditer(query))
        distinct_flows = []
        for m in matches:
            flow = m.group(0)
            if flow not in distinct_flows:
                distinct_flows.append(flow)
        if len(distinct_flows) < 2:
            out.append(task)
            continue
        # 仅当所有流向之间只隔连接符（连续枚举）时才安全拆分，避免误拆多分句。
        if not all(_FLOW_SEPARATOR_RE.match(query[m.end():matches[i + 1].start()])
                   for i, m in enumerate(matches[:-1])):
            out.append(task)
            continue

        prefix = query[:matches[0].start()].rstrip("、，,和及与 ")
        suffix = ""
        tail = query[matches[-1].end():]
        suffix_m = _FLOW_MEASURE_SUFFIX_RE.match(tail)
        if suffix_m:
            suffix = suffix_m.group(1)
        for flow in distinct_flows:
            next_id += 1
            sub_query = re.sub(r"\s+", " ", f"{prefix}{flow}{suffix}").strip()
            out.append({
                "id": next_id,
                "query": sub_query,
                "title": f"{flow}{suffix or '量'}",
                "dependencies": [],
                "execution": "sql",
                "post_process": None,
            })
    return out


# ==========================================================================
# 提示词模板 (Prompts)
# ==========================================================================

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
你是一个任务拆分器。你的任务是从用户提问中识别出多个独立的子问题，然后**原样提取**出来。

⚠️ 核心原则（最高优先级）：
- 你的工作是"切割"，不是"翻译"或"总结"
- 每个子问题的 query 必须**直接从用户原始提问中原样截取**，一字不改
- 唯一允许的改动：如果业务规则中定义了某个术语的具体过滤条件（如"流失会员 = 180天未登录"），可以在原句后追加括号补充，例如"有多少流失会员（超过180天未登录的用户）"
- 严禁自行总结、改写、近义词替换、扩展用户原话
- title 字段也从用户原话中提取关键词，不要自己概括

示例：
  用户: "2025年有多少新增会员，有多少流失会员"
  正确拆解：
    - id:1, query:"2025年有多少新增会员", title:"新增会员数"
    - id:2, query:"2025年有多少流失会员", title:"流失会员数"
  错误拆解：
    - query:"2025年新增会员数量统计"（擅自改写）
    - query:"2025年会员增长情况"（擅自总结）
    - query:"异常积分查询数"（凭空创造）

要求：
1. 每个子问题应包含完整的限定条件（时间范围、维度筛选等），使其可以独立查询
2. 子问题之间如果存在依赖关系（B 需要 A 的结果才能计算），请在 dependencies 中标注 A 的 id
3. 每个子问题给予简洁的业务标题
4. 无依赖的子问题应并列，以便并行执行
5. 拆解数量通常 2~4 个，不要过多
6. 如果某个子问题只需要基于其他子结果做二次计算，不需要新 SQL，请设置 execution="derived"，并给出 post_process

【多流向/并列指标拆解铁律（最高优先级，防止单条 SQL 过于复杂导致超时）】
- 当同一业务维度下并列多个**独立的流向或指标**（典型如"入库、出库、调入、调出、退入、退出、退货、退换"）时，
  必须把**每个流向/指标拆成一个独立子任务**，禁止合并成"调入调出及退换货量"这类
  需要多分支 UNION ALL / CASE WHEN 才能一次算完的子任务。
- 每个拆分出的子任务 query 仍是原句的"原样截取 + 收窄到单一流向"，例如：
  原句"以渠道商为维度统计入库、出库、调入、调出、退入、退出数量"应拆为 6 个子任务：
  "以渠道商为维度统计入库数量"、"以渠道商为维度统计出库数量"、"以渠道商为维度统计调入数量"、
  "以渠道商为维度统计调出数量"、"以渠道商为维度统计退入数量"、"以渠道商为维度统计退出数量"。
- 拆解数量不再限制为 4 个以内：当同一维度下并列多个独立流向/指标时，每个流向一个子任务，数量可超过 4 个。
- 判断"是否可合并"的底线：如果合并后的子任务需要把多个不共享同一列值域的量加进一条 SQL 才能算出，
  就必须拆分。

⚠️ 术语保真（最高优先级）：
- 子问题的 query 必须逐字保留用户原始问题中的业务术语（如"流失会员""高价值用户""复购率"等），严禁替换为近义词、自行扩展或创造新概念
- 如果业务规则中定义了某个术语（如"流失会员 = 超过180天未登录的用户"），请在 query 中引用该术语名称，不要用定义展开替代
- 严禁在子问题中引入原始问题和业务规则中都未出现的新术语或新概念
- title 字段也应与原始问题的用语保持一致

历史对话上下文（如有，用于消解指代词如"上面"、"那个"等）：
{context_str}

相关表结构参考：
{ddl}

已命中的业务规则与术语定义（如有匹配请在必要时以括号补充）：
{matched_rules}

用户原始问题：
{question}

输出严格 JSON 数组，不要包含任何其他文字。其中 query 字段请用自然语言描述取数逻辑，不要出现 SQL：
[
    {{"id": 1, "query": "用自然语言描述子问题1的取数逻辑", "dependencies": [], "title": "业务标题1", "execution": "sql"}},
    {{"id": 2, "query": "用自然语言描述子问题2的取数逻辑", "dependencies": [], "title": "业务标题2", "execution": "sql"}},
    {{"id": 3, "query": "用自然语言描述子问题3的取数逻辑（依赖子问题1的结果）", "dependencies": [1], "title": "业务标题3", "execution": "derived",
        "post_process": {{"type": "ratio", "numerator_id": 2, "denominator_id": 1, "description": "子问题2与子问题1的占比"}}}}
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
    """
    复杂问题多智能体管线引擎。

    将复杂的自然语言数据查询问题自动拆解为多个独立的子任务，
    通过拓扑排序分组并行执行，最后汇总为连贯的业务分析报告。

    属性总览：
    - tenant_vn: 租户专属的 Vanna 实例（含向量检索和 SQL 执行能力）
    - client/model: 主 LLM 客户端及模型名，用于 SQL 生成与汇总
    - planner_client/planner_model: 轻量规划模型，用于复杂度判断和子任务拆解
    - settings: 租户配置（温度、超时、max_limit 等）
    - dialect: 数据库方言（sqlite/mysql/pg 等）
    - isolation_customer_id: 数据隔离所需的 CustomerId 值
    - sub_task_prompt_base: 每个子任务 prompt 的基础部分（含隔离/语法规则）
    """

    def __init__(self, tenant_vn, llm_client, llm_model, tenant_settings,
                 dialect, isolation_customer_id, tenant_id, username,
                 active_db_name, selected_llm_id,
                 sub_task_prompt_base="", planner_llm_client=None,
                 planner_llm_model: str | None = None,
                 analysis_run_id: str | None = None,
                 template_definition: dict | None = None,
                 business_kb_vn=None,
                 preferred_table_names: set[str] | None = None):
        self.tenant_vn = tenant_vn
        if business_kb_vn is None:
            logger.warning("ComplexQueryEngine 未传入共享业务知识库实例，将回退到数据源实例")
        self.business_kb_vn = business_kb_vn or tenant_vn
        self.client = llm_client
        self.model = llm_model
        self.planner_client = planner_llm_client or llm_client
        self.planner_model = planner_llm_model or llm_model
        # 由上游 LLM 来源精选确认的"优先物理表"（小写表名），子任务检索 DDL 时
        # 作为最高优先级补充表召回，避免子任务重新退化成宽泛的全量候选。
        self.preferred_table_names = preferred_table_names or set()
        self.settings = tenant_settings
        self.dialect = dialect
        self.isolation_customer_id = isolation_customer_id
        self.tenant_id = tenant_id
        self.username = username
        self.active_db_name = active_db_name
        self.selected_llm_id = selected_llm_id
        self.sub_task_prompt_base = sub_task_prompt_base
        self.analysis_run_id = analysis_run_id
        self.template_definition = template_definition or {}
        self.token_usage = new_token_usage()
        # 语料缓存：在 run() 生命周期内惰性加载一次，避免每个子任务重复读取
        self._ddl_corpus_cache: list[str] | None = None
        self._keyword_docs_cache: list[str] | None = None
        self._cache_lock = threading.Lock()
        self._runtime_deadline: float | None = None
        self._subtask_runtime_state: dict[int, dict] = {}
        self._subtask_runtime_lock = threading.Lock()
        default_ddl_top_k = get_default_tenant_settings()["rag_ddl_top_k"]
        self.rag_ddl_top_k = max(1, min(
            int(self.settings.get("rag_ddl_top_k", default_ddl_top_k)), 20
        ))
        self.rag_vector_max_distance = max(
            0.01, min(float(self.settings.get("rag_vector_max_distance", 1.2)), 4.0)
        )

    # =========================================================
    #  LLM 调用辅助
    # =========================================================

    def _call_llm(self, prompt: str, temperature: float = 0.0,
                  client=None, model: str | None = None) -> str:
        """
        调用 LLM 并返回原始响应文本。

        所有阶段（规划、拆解、汇总）均通过此方法调用 LLM，
        统一异常处理和 temperature 控制。

        Args:
            prompt: 完整的提示词文本
            temperature: LLM 采样温度，默认 0.0（确定性输出，防止术语漂移）

        Returns:
            str: LLM 的原始响应文本（已去除首尾空白）
        """
        try:
            active_client = client or self.client
            active_model = model or self.model
            request_timeout = max(1.0, float(self.settings.get("llm_timeout_sec", 100)))
            if self._runtime_deadline is not None:
                remaining = self._runtime_deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("复杂分析已达到总运行时限")
                request_timeout = min(request_timeout, remaining)
            llm_started = time.monotonic()
            logger.info(
                "complex_phase_llm_started",
                analysis_run_id=self.analysis_run_id,
                model=active_model,
                prompt_chars=len(prompt or ""),
                request_timeout_sec=round(request_timeout, 3),
            )
            try:
                resp = create_chat_completion_with_wall_timeout(
                    active_client,
                    {
                        "model": active_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": temperature,
                        "timeout": request_timeout,
                    },
                    request_timeout,
                )
            except Exception as exc:
                logger.warning(
                    "complex_phase_llm_failed",
                    analysis_run_id=self.analysis_run_id,
                    model=active_model,
                    elapsed_ms=round((time.monotonic() - llm_started) * 1000),
                    error_type=type(exc).__name__,
                    error=str(exc)[:500],
                )
                raise
            logger.info(
                "complex_phase_llm_finished",
                analysis_run_id=self.analysis_run_id,
                model=active_model,
                elapsed_ms=round((time.monotonic() - llm_started) * 1000),
            )
            content = resp.choices[0].message.content.strip()
            add_token_usage(
                self.token_usage,
                extract_llm_token_usage(resp, prompt, content, active_model),
            )
            return content
        except Exception as e:
            raise RuntimeError(f"LLM 调用失败: {str(e)}")

    def _normalize_sub_tasks(self, sub_tasks: list) -> list:
        """修正子任务字段，避免缺失或类型错误"""
        normalized = []
        seen_ids = set()
        for idx, t in enumerate(sub_tasks or [], start=1):
            task_id = t.get("id", idx)
            if task_id in seen_ids:
                task_id = max(seen_ids) + 1
            seen_ids.add(task_id)

            dependencies = t.get("dependencies") or []
            if not isinstance(dependencies, list):
                dependencies = []

            execution = t.get("execution") or "sql"
            if execution not in {"sql", "derived"}:
                execution = "sql"

            normalized.append({
                "id": task_id,
                "query": str(t.get("query") or ""),
                "dependencies": dependencies,
                "title": str(t.get("title") or ""),
                "execution": execution,
                "post_process": t.get("post_process") if isinstance(t.get("post_process"), dict) else None,
            })
        return normalized

    def _extract_numeric_value(self, data):
        """尝试从子任务结果中提取单个数值"""
        if data is None:
            return None
        if isinstance(data, (int, float, decimal.Decimal)):
            return float(data)
        if isinstance(data, list):
            if not data:
                return None
            if all(isinstance(x, (int, float, decimal.Decimal)) for x in data):
                return float(sum(data))
            if len(data) == 1 and isinstance(data[0], dict):
                return self._extract_numeric_value(data[0])
            # 尝试从第一行找数值列
            if isinstance(data[0], dict):
                return self._extract_numeric_value(data[0])
        if isinstance(data, dict):
            # 优先常见字段名
            for key in ("value", "count", "total", "amount", "num"):
                if key in data and isinstance(data[key], (int, float, decimal.Decimal)):
                    return float(data[key])
            # 退化到第一个数值字段
            for value in data.values():
                if isinstance(value, (int, float, decimal.Decimal)):
                    return float(value)
        return None

    def _build_dependency_context(self, dep_ids: list, completed: dict) -> str:
        """构建上游依赖结果摘要，注入到下游提示词"""
        if not dep_ids:
            return ""
        lines = []
        for dep_id in dep_ids:
            dep = completed.get(dep_id)
            if not dep:
                lines.append(f"- 子任务 {dep_id}：未找到结果")
                continue
            title = dep.get("title", f"子任务 {dep_id}")
            query = dep.get("query", "")
            data = dep.get("data") or []
            error = dep.get("error")
            if error:
                lines.append(f"- {title}：执行失败 - {error}")
                continue
            row_count = len(data) if isinstance(data, list) else 0
            preview = ""
            if isinstance(data, list) and data:
                preview = json.dumps(data[:3], ensure_ascii=False, default=str)
            numeric_value = self._extract_numeric_value(data)
            numeric_summary = f"；提取到数值={numeric_value}" if numeric_value is not None else ""
            lines.append(f"- {title}：{query}（{row_count} 行）{numeric_summary}\n  示例: {preview}")
        return "\n".join(lines)

    def _infer_post_process_type(self, query: str) -> str:
        if re.search(r"占比|比例|率", query):
            return "ratio"
        if re.search(r"增长|提升|下降|减少", query):
            return "growth_rate"
        if re.search(r"差值|差额|对比", query):
            return "difference"
        return "sum"

    def _compute_derived_sub_task(self, sub_task: dict, completed: dict) -> dict:
        """基于依赖结果做二次计算"""
        start_time = time.time()
        dep_ids = sub_task.get("dependencies") or []
        if not dep_ids:
            return {
                "id": sub_task["id"],
                "query": sub_task.get("query", ""),
                "title": sub_task.get("title", ""),
                "sql": None,
                "data": [],
                "chart_suggestion": "text_only",
                "error": "派生任务缺少 dependencies",
                "elapsed_time": time.time() - start_time,
                "derived_from": [],
                "post_process": sub_task.get("post_process"),
                "dependencies": dep_ids,
                "execution": "derived",
            }

        spec = sub_task.get("post_process") or {}
        process_type = spec.get("type") or self._infer_post_process_type(sub_task.get("query", ""))

        def get_value_by_id(task_id):
            dep = completed.get(task_id)
            if not dep or dep.get("error"):
                return None
            return self._extract_numeric_value(dep.get("data"))

        result_value = None
        error = None

        if process_type in {"ratio", "growth_rate", "difference"}:
            numerator_id = spec.get("numerator_id")
            denominator_id = spec.get("denominator_id")
            if not numerator_id or not denominator_id:
                if len(dep_ids) >= 2:
                    numerator_id, denominator_id = dep_ids[:2]
            numerator = get_value_by_id(numerator_id) if numerator_id else None
            denominator = get_value_by_id(denominator_id) if denominator_id else None
            if numerator is None or denominator is None:
                error = "派生计算缺少可用的数值结果"
            else:
                if process_type == "ratio":
                    result_value = round(numerator / denominator, 4) if denominator != 0 else None
                elif process_type == "growth_rate":
                    result_value = round((numerator - denominator) / denominator, 4) if denominator != 0 else None
                else:
                    result_value = round(numerator - denominator, 4)
        elif process_type == "sum":
            values = []
            for dep_id in dep_ids:
                v = get_value_by_id(dep_id)
                if v is not None:
                    values.append(v)
            if values:
                result_value = round(sum(values), 4)
            else:
                error = "派生计算未找到可用数值"
        else:
            error = f"不支持的派生计算类型: {process_type}"

        if result_value is None and not error:
            error = "派生计算结果为空"

        data = [] if error else [{"metric": sub_task.get("title") or "派生指标", "value": result_value}]

        return {
            "id": sub_task["id"],
            "query": sub_task.get("query", ""),
            "title": sub_task.get("title", ""),
            "sql": None,
            "data": data,
            "chart_suggestion": "text_only",
            "error": error,
            "elapsed_time": time.time() - start_time,
            "derived_from": dep_ids,
            "post_process": spec,
            "dependencies": dep_ids,
            "execution": "derived",
        }

    # =========================================================
    #  Phase 1: 规划 (Plan) — 判断问题复杂度
    # =========================================================

    def plan(self, question: str, context_str: str = "") -> dict:
        """
        判断用户问题是否为需要拆解的复杂问题。

        使用 PLANNER_PROMPT 模板让 LLM 分析问题的结构特征，
        返回复杂度和预计子查询数量。

        Args:
            question: 用户的自然语言问题
            context_str: 历史对话上下文（可选）

        Returns:
            dict: {"is_complex": bool, "reason": str, "estimated_sub_queries": int}
        """
        prompt = PLANNER_PROMPT.format(
            question=question,
            context_str=context_str or "无历史上下文",
        )
        try:
            raw = self._call_llm(
                prompt,
                0.0,
                client=self.planner_client,
                model=self.planner_model,
            )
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
    #  Phase 2: 拆解 (Decompose) — 分解为子任务
    # =========================================================

    def decompose(self, question: str, context_str: str = "", ddl: str = "",
                  matched_rules_text: str = "") -> list:
        """
        将复杂问题拆解为独立的子任务列表。

        使用 DECOMPOSER_PROMPT 模板（temperature=0.0），
        强调"原样截取"用户问题，禁止术语改写和自行总结。

        Args:
            question: 用户原始问题
            context_str: 历史对话上下文
            ddl: 相关表的 DDL 信息，帮助 LLM 理解表结构
            matched_rules_text: 已匹配的业务规则文本

        Returns:
            list[dict]: 子任务列表 [{"id", "query", "dependencies", "title"}, ...]
                        拆解失败时降级为单个综合查询任务
        """
        prompt = DECOMPOSER_PROMPT.format(
            question=question,
            context_str=context_str or "无历史上下文",
            ddl=ddl or "无可用表结构",
            matched_rules=matched_rules_text or "无预召回业务规则",
        )
        try:
            raw = self._call_llm(
                prompt,
                0.0,
                client=self.planner_client,
                model=self.planner_model,
            )
            raw = raw.replace("```json", "").replace("```", "").strip()
            # 从响应中提取 JSON 数组
            array_match = re.search(r'\[.*\]', raw, re.DOTALL)
            if not array_match:
                raise ValueError("未找到 JSON 数组")
            sub_tasks = json.loads(array_match.group())
            if not sub_tasks or not isinstance(sub_tasks, list):
                raise ValueError("拆解结果为空或格式错误")
            return sub_tasks
        except Exception as e:
            logger.warning(f"拆解失败: {e}")
            # 降级：整个问题作为一个无依赖的子任务
            return [{"id": 1, "query": question, "dependencies": [], "title": "综合查询"}]

    # =========================================================
    #  Phase 3: 调度 (Dispatch) — 拓扑排序分组
    # =========================================================

    def dispatch(self, sub_tasks: list) -> list:
        """
        对子任务进行拓扑排序，按依赖关系分组为批次。

        算法：
        1. 基于 dependencies 计算每个任务的入度
        2. 使用 Kahn 算法进行拓扑排序
        3. 按拓扑层级分组：无依赖的任务为批次 0，
           依赖批次 0 的任务为批次 1，以此类推
        4. 同一批次内的任务可安全并行执行

        Args:
            sub_tasks: 含 dependencies 的子任务列表

        Returns:
            list[list[dict]]: 按拓扑层级分组的批次列表，
                              每个批次是一个可并行执行的子任务列表
        """
        n = len(sub_tasks)
        task_map = {t["id"]: t for t in sub_tasks}

        # 计算每个任务的入度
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

        # 环路检测：若存在循环依赖，sorted_ids 会缺少对应任务，降级为单批次串行执行
        if len(sorted_ids) != len(sub_tasks):
            logger.warning("子任务依赖图存在循环，降级为单批次串行执行")
            return [sub_tasks]

        # 按拓扑序分组为批次（必须用 sorted_ids 而非 ID 升序，否则依赖 ID 较大时批次计算错误）
        batch_of = {t["id"]: 0 for t in sub_tasks}
        for tid in sorted_ids:
            t = task_map[tid]
            if not t.get("dependencies"):
                batch_of[tid] = 0
            else:
                max_dep_batch = max(batch_of.get(dep, 0) for dep in t["dependencies"])
                batch_of[tid] = max_dep_batch + 1

        batches = []
        for t in sorted(sub_tasks, key=lambda t: t["id"]):
            batch_idx = batch_of[t["id"]]
            while len(batches) <= batch_idx:
                batches.append([])
            batches[batch_idx].append(t)

        return batches

    # =========================================================
    #  Phase 4: 执行 (Execute) — 单子任务处理
    # =========================================================

    def execute_single_sub_task(self, sub_task: dict, dependency_context: str = "",
                                on_progress=None, cancellation_probe=None,
                                deadline_monotonic: float | None = None) -> dict:
        """
        执行单个子任务：独立召回 → SQL 生成 → 审查 → 执行。

        每个子任务独立进行：
        1. RAG 召回：为该子任务的 query 单独检索 DDL 和业务规则
        2. SQL 生成：构建 task_prompt 并调用共享管线 run_sql_generation_pipeline
        3. 结果组装：返回标准化的 SubTaskResult 结构

        Args:
            sub_task: {"id", "query", "dependencies", "title"}

        Returns:
            dict: 含 sql, data, error, elapsed_time, matched_rules 等字段的结果
        """
        query = sub_task["query"]
        title = sub_task.get("title", "")
        start_time = time.time()
        started_monotonic = time.monotonic()

        def mark_phase(phase: str, **detail):
            now = time.monotonic()
            safe_detail = {
                key: value for key, value in detail.items()
                if key not in {"sql", "prompt", "query", "data"}
            }
            with self._subtask_runtime_lock:
                previous = self._subtask_runtime_state.get(sub_task["id"]) or {}
                phase_started = (
                    previous.get("phase_started_monotonic", now)
                    if previous.get("phase") == phase else now
                )
                state = {
                    **previous,
                    "phase": phase,
                    "phase_started_monotonic": phase_started,
                    "last_update_monotonic": now,
                    "task_started_monotonic": started_monotonic,
                    **safe_detail,
                }
                self._subtask_runtime_state[sub_task["id"]] = state
            logger.info(
                "complex_subtask_stage",
                analysis_run_id=self.analysis_run_id,
                subtask_id=sub_task["id"],
                subtask_title=title,
                phase=phase,
                total_elapsed_ms=round((now - started_monotonic) * 1000),
                phase_elapsed_ms=round((now - phase_started) * 1000),
                remaining_ms=(
                    round(max(0.0, deadline_monotonic - now) * 1000)
                    if deadline_monotonic is not None else None
                ),
                **safe_detail,
            )

        def task_progress(stage: str, message: str, detail=None):
            mark_phase(
                f"pipeline.{stage}",
                message=str(message or "")[:500],
                **(detail or {}),
            )
            if on_progress:
                on_progress(stage, f"子任务「{title or sub_task['id']}」：{message}", {
                    "subtask_id": sub_task["id"],
                    "subtask_title": title,
                    **(detail or {}),
                })

        active_probe = cancellation_probe or getattr(self, "_cancellation_probe", None)
        mark_phase("subtask.started", configured_ddl_top_k=self.rag_ddl_top_k)
        if active_probe and active_probe():
            raise ExecutionCancelledError("子任务已取消或超时")
        task_progress("generating_sql", "正在检索相关表结构与业务规则…")

        # 为该子任务独立召回 DDL（混合检索，与主流程保持一致）
        ddl_corpus_started = time.monotonic()
        mark_phase("rag.ddl_corpus")
        if self._ddl_corpus_cache is None:
            with self._cache_lock:
                if self._ddl_corpus_cache is None:
                    self._ddl_corpus_cache = _load_ddl_docs_from_training_data(self.tenant_vn)
        logger.info(
            "complex_subtask_rag_ddl_corpus_finished",
            analysis_run_id=self.analysis_run_id,
            subtask_id=sub_task["id"],
            elapsed_ms=round((time.monotonic() - ddl_corpus_started) * 1000),
            corpus_items=len(self._ddl_corpus_cache or []),
        )
        vector_ddl_started = time.monotonic()
        mark_phase("rag.ddl_vector")
        vector_ddl = retrieve_related_ddl_multi_intent(
            self.tenant_vn,
            query,
            max_distance=self.rag_vector_max_distance,
        )
        logger.info(
            "complex_subtask_rag_ddl_vector_finished",
            analysis_run_id=self.analysis_run_id,
            subtask_id=sub_task["id"],
            elapsed_ms=round((time.monotonic() - vector_ddl_started) * 1000),
            result_chars=len(str(vector_ddl or "")),
        )
        ddl_merge_started = time.monotonic()
        mark_phase("rag.ddl_merge")
        related_ddl = hybrid_retrieve_ddl(
            query=query,
            vector_ddl=vector_ddl,
            ddl_corpus=self._ddl_corpus_cache,
            max_items=self.rag_ddl_top_k,
        )
        logger.info(
            "complex_subtask_rag_ddl_merge_finished",
            analysis_run_id=self.analysis_run_id,
            subtask_id=sub_task["id"],
            elapsed_ms=round((time.monotonic() - ddl_merge_started) * 1000),
            configured_top_k=self.rag_ddl_top_k,
            ddl_chars=len(related_ddl or ""),
            ddl_table_count=len(re.findall(r"\bCREATE\s+(?:TEMPORARY\s+)?TABLE\b", related_ddl or "", re.IGNORECASE)),
        )
        # 为子任务独立召回业务规则（混合检索 + 范围过滤，不 monkey-patch 单例）
        matched_rules_prompt = ""
        top_rules = []
        forced_table_candidates: set[str] = set()
        forbidden_table_candidates: set[str] = set()
        try:
            rule_corpus_started = time.monotonic()
            mark_phase("rag.rule_corpus")
            if self._keyword_docs_cache is None:
                with self._cache_lock:
                    if self._keyword_docs_cache is None:
                        self._keyword_docs_cache = _load_keyword_docs_from_training_data(
                            self.business_kb_vn, self.username, self.tenant_id
                        )
            logger.info(
                "complex_subtask_rag_rule_corpus_finished",
                analysis_run_id=self.analysis_run_id,
                subtask_id=sub_task["id"],
                elapsed_ms=round((time.monotonic() - rule_corpus_started) * 1000),
                corpus_items=len(self._keyword_docs_cache or []),
            )
            vector_rule_started = time.monotonic()
            mark_phase("rag.rule_vector")
            _raw_docs = self.business_kb_vn.get_related_documentation(question=query) or []
            logger.info(
                "complex_subtask_rag_rule_vector_finished",
                analysis_run_id=self.analysis_run_id,
                subtask_id=sub_task["id"],
                elapsed_ms=round((time.monotonic() - vector_rule_started) * 1000),
                result_items=len(_raw_docs or []),
            )
            rule_merge_started = time.monotonic()
            mark_phase("rag.rule_merge")
            _valid_vector_docs = _filter_rule_docs_by_scope(_raw_docs, self.username, self.tenant_id)
            rule_docs = hybrid_retrieve_rule_docs(
                query=query,
                vector_docs=_valid_vector_docs,
                keyword_corpus_docs=self._keyword_docs_cache,
                max_items=8,
            ) or []
            if rule_docs:
                top_rules = list(rule_docs[:3])
                matched_rules_prompt = build_matched_rules_prompt(top_rules, max_items=3)
            if ENABLE_RULE_STRICT_TABLE_CHECK:
                forced_table_candidates, forbidden_table_candidates = extract_rule_table_constraints(top_rules)
            logger.info(
                "complex_subtask_rag_rule_merge_finished",
                analysis_run_id=self.analysis_run_id,
                subtask_id=sub_task["id"],
                elapsed_ms=round((time.monotonic() - rule_merge_started) * 1000),
                matched_rule_count=len(top_rules),
            )
        except Exception as e:
            logger.warning(f"子任务 {sub_task['id']} 规则召回失败: {e}")

        # Rules are retrieved after the initial DDL call.  Re-run the local
        # fusion with their explicit table references so complex subtasks do
        # not lose the same business-term -> physical-table bridge used by the
        # normal chat path.
        available_ddl_tables = extract_table_names_from_ddl("\n\n".join(self._ddl_corpus_cache))
        rule_supplemental_tables = extract_rule_referenced_tables(
            top_rules,
            max_docs=3,
            available_table_names=available_ddl_tables,
        )
        rule_supplemental_tables.update(forced_table_candidates)
        # 上游 LLM 来源精选确认的优先表，作为子任务 DDL 召回的补充证据，
        # 使子任务的表选择与整条链路的"精选表"保持一致。
        rule_supplemental_tables.update(self.preferred_table_names or set())
        if rule_supplemental_tables:
            required_table_names = (
                set(forced_table_candidates) | set(self.preferred_table_names or set())
            ) & available_ddl_tables
            related_ddl = hybrid_retrieve_ddl(
                query=query,
                vector_ddl=vector_ddl,
                ddl_corpus=self._ddl_corpus_cache,
                max_items=self.rag_ddl_top_k,
                supplemental_table_names=rule_supplemental_tables,
                required_table_names=required_table_names,
            )

        # The rule/preferred-table pass above can materially change the DDL.
        # Build the prompt section only after that pass so SQL generation sees
        # the same schema that validation and tenant-isolation checks use.
        ddl_section = f"\n【当前任务涉及的表结构参考】\n{related_ddl}\n" if related_ddl else ""

        if not related_ddl:
            return self._failed_sub_task_result(
                sub_task,
                "RAG 未召回可用表结构，已停止生成 SQL，避免猜表或猜字段。",
                elapsed_time=time.time() - start_time,
            )

        if active_probe and active_probe():
            raise ExecutionCancelledError("子任务已取消或超时")
        task_progress("generating_sql", "检索完成，正在生成并校验 SQL…")

        dependency_section = ""
        if dependency_context:
            dependency_section = f"\n【上游子任务结果（可用于本任务二次筛选/计算）】\n{dependency_context}\n"

        task_prompt = f"""{ddl_section}
    {matched_rules_prompt}
    {self.sub_task_prompt_base}
    {dependency_section}


    子问题：{query}"""

        # 调用共享 SQL 生成管线
        mark_phase(
            "sql_pipeline.started",
            prompt_chars=len(task_prompt),
            ddl_chars=len(related_ddl or ""),
            matched_rule_count=len(top_rules),
        )
        sql_pipeline_started = time.monotonic()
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
            enable_isolation_injection=True,
            pre_generated_sql=None,
            forced_table_candidates=forced_table_candidates if ENABLE_RULE_STRICT_TABLE_CHECK else None,
            forbidden_table_candidates=forbidden_table_candidates if ENABLE_RULE_STRICT_TABLE_CHECK else None,
            ddl=related_ddl,
            matched_rules=top_rules,
            enable_llm_review=bool(self.settings.get("analysis_llm_sql_review_enabled", False)),
            can_stream_sql_draft=True,
            on_progress=task_progress,
            cancellation_scope=self.analysis_run_id,
            cancellation_probe=active_probe,
            llm_timeout_sec=float(self.settings.get("llm_timeout_sec", 100)),
            deadline_monotonic=deadline_monotonic,
        )
        logger.info(
            "complex_subtask_sql_pipeline_finished",
            analysis_run_id=self.analysis_run_id,
            subtask_id=sub_task["id"],
            elapsed_ms=round((time.monotonic() - sql_pipeline_started) * 1000),
            has_sql=bool(pipeline_result.get("sql")),
            has_error=bool(pipeline_result.get("error")),
            timing_stages=[item.get("stage") for item in (pipeline_result.get("timings") or [])],
        )

        elapsed = time.time() - start_time
        thought_process = pipeline_result.get("thought_process", "")

        # 构建标准化的子结果
        if pipeline_result.get("is_pseudo_sql"):
            pseudo_type = pipeline_result.get("pseudo_type") or "clarify"
            pseudo_message = pipeline_result.get("pseudo_message") or "请补充查询所需的业务口径。"
            if pseudo_type == "clarify":
                return {
                    "id": sub_task["id"],
                    "query": query,
                    "title": title,
                    "dependencies": sub_task.get("dependencies"),
                    "execution": sub_task.get("execution"),
                    "post_process": sub_task.get("post_process"),
                    "sql": None,
                    "data": [],
                    "chart_suggestion": "text_only",
                    "error": None,
                    "clarification_required": True,
                    "clarification_message": pseudo_message,
                    "elapsed_time": elapsed,
                    "thought_process": thought_process,
                    "token_usage": pipeline_result.get("token_usage") or {},
                    "timings": pipeline_result.get("timings") or [],
                    "sql_generation_prompt": task_prompt,
                    "matched_rules": top_rules,
                }
            # CHAT is meaningful only as a top-level response. A SQL subtask
            # cannot satisfy its contract with conversational text.
            pipeline_result = {
                **pipeline_result,
                "error": pseudo_message or "子任务未生成可执行 SQL",
            }

        if pipeline_result["error"]:
            return {
                "id": sub_task["id"],
                "query": query,
                "title": title,
                "dependencies": sub_task.get("dependencies"),
                "execution": sub_task.get("execution"),
                "post_process": sub_task.get("post_process"),
                "sql": pipeline_result["sql"],
                "data": [],
                "chart_suggestion": "text_only",
                "error": pipeline_result["error"],
                "elapsed_time": elapsed,
                "thought_process": thought_process,
                "token_usage": pipeline_result.get("token_usage") or {},
                "timings": pipeline_result.get("timings") or [],
                "sql_generation_prompt": task_prompt,
                "matched_rules": top_rules,
            }

        return {
            "id": sub_task["id"],
            "query": query,
            "title": title,
            "dependencies": sub_task.get("dependencies"),
            "execution": sub_task.get("execution"),
            "post_process": sub_task.get("post_process"),
            "sql": pipeline_result["sql"],
            "data": pipeline_result["data"],
            "chart_suggestion": pipeline_result["chart_suggestion"],
            "error": None,
            "elapsed_time": elapsed,
            "thought_process": thought_process,
            "token_usage": pipeline_result.get("token_usage") or {},
            "timings": pipeline_result.get("timings") or [],
            "sql_generation_prompt": task_prompt,
            "matched_rules": top_rules,
        }

    @staticmethod
    def _failed_sub_task_result(sub_task: dict, error: str, elapsed_time: float = 0.0) -> dict:
        """Build a stable partial result when one task cannot finish in budget."""
        return {
            "id": sub_task["id"],
            "query": sub_task.get("query", ""),
            "title": sub_task.get("title", ""),
            "dependencies": sub_task.get("dependencies") or [],
            "execution": sub_task.get("execution") or "sql",
            "post_process": sub_task.get("post_process"),
            "sql": None,
            "data": [],
            "chart_suggestion": "text_only",
            "error": error,
            "elapsed_time": round(max(0.0, elapsed_time), 4),
            "thought_process": "",
            "token_usage": {},
            "timings": [],
            "sql_generation_prompt": "",
            "matched_rules": [],
        }

    @staticmethod
    def _skipped_sub_task_result(sub_task: dict, reason: str) -> dict:
        """Close a dependent step without presenting it as an execution failure."""
        return {
            "id": sub_task["id"],
            "query": sub_task.get("query", ""),
            "title": sub_task.get("title", ""),
            "dependencies": sub_task.get("dependencies") or [],
            "execution": sub_task.get("execution") or "sql",
            "post_process": sub_task.get("post_process"),
            "sql": None,
            "data": [],
            "chart_suggestion": "text_only",
            "error": None,
            "skipped": True,
            "skip_reason": reason,
            "elapsed_time": 0.0,
            "thought_process": "",
            "token_usage": {},
            "timings": [],
            "sql_generation_prompt": "",
            "matched_rules": [],
        }

    # =========================================================
    #  Phase 5: 验证 (Verify) — 记录失败信息
    # =========================================================

    def verify_and_retry(self, results: list) -> list:
        """
        验证所有子任务的执行结果。

        当前实现为记录失败信息到日志，
        后续可扩展为自动重试失败的子任务。

        Args:
            results: 子任务结果列表

        Returns:
            list: 原样返回结果列表（已记录失败日志）
        """
        for r in results:
            if r.get("error"):
                logger.warning(f"子任务 {r['id']} 失败: {r['error']}")
        return results

    # =========================================================
    #  Phase 6: 汇总 (Summarize) — 合并为业务报告
    # =========================================================

    def summarize(self, original_question: str, sub_results: list) -> str:
        """
        将多个子查询结果汇总为连贯的业务分析回答。

        使用 SUMMARIZER_PROMPT 模板让 LLM 将分散的子结果
        合并为核心结论 + 详细分析 + 业务建议的三段式报告。

        Args:
            original_question: 用户原始提问
            sub_results: 各子任务的执行结果列表

        Returns:
            str: Markdown 格式的综合分析报告
        """
        # 将子结果格式化为结构化文本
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
            # 降级：手动拼接结果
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
    #  深度思考生成（聚合各子任务的 <think> 内容）
    # =========================================================

    def _generate_thought_process(self, question: str, plan_reason: str,
                                   sub_tasks: list, all_results: list) -> str:
        """
        聚合各子任务的 <think> 内容，生成与简单问题格式一致的深度思考报告。

        不发起额外 LLM 调用，直接从各子任务结果中提取和拼接已有的思考内容，
        按"业务意图 → 取数步骤 → 技术映射"三段式组织。

        Args:
            question: 用户原始问题
            plan_reason: 规划阶段的复杂度判断原因
            sub_tasks: 拆解后的子任务列表
            all_results: 各子任务的执行结果列表

        Returns:
            str: 三段式深度思考报告
        """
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
    #  完整管线入口
    # =========================================================

    def run(self, question: str, context_str: str = "", ddl: str = "",
            matched_rules_text: str = "", on_progress=None, on_event=None,
            should_stop=None, on_artifact=None) -> dict:
        """
        执行完整的多智能体管线。

        五阶段流程（复杂度判断已并入拆解阶段，不再单独调用 plan 消耗一次 LLM）：
        1. Decompose: 拆解为子任务列表，拆解失败（fallback 原样返回问题）视为简单直接降级
        2. Dispatch: Kahn 拓扑排序分组
        3. Execute: 按批次并行执行子任务（ThreadPoolExecutor）
        4. Verify: 记录失败信息
        5. Summarize: 构建深度思考报告

        Args:
            question: 用户原始问题
            context_str: 历史对话上下文
            ddl: 相关表的 DDL 信息
            matched_rules_text: 预召回的业务规则文本
            on_progress: 回调函数 (stage, message)，用于 SSE 进度推送
            on_event: 回调函数 (event_type, payload)，用于推送真实中间结果

        Returns:
            dict: {
                "mode": "complex" | "simple",
                "thought_process": str,
                "sub_results": list[SubTaskResult],
                "total_elapsed_time": float,
                "plan_reason": str,
            }
        """
        pipeline_start = time.time()
        runtime_limit_sec = max(0.05, float(self.settings.get("analysis_max_runtime_sec", 180)))
        decompose_limit_sec = max(0.05, float(
            self.settings.get("complex_decompose_timeout_sec", 90)
        ))
        _p = on_progress or (lambda s, m, detail=None: None)
        _event = on_event or (lambda event_type, payload: None)
        _artifact = on_artifact or (lambda result: None)
        _should_stop = should_stop or (lambda: False)
        self._cancellation_probe = _should_stop

        def _ensure_active():
            if _should_stop():
                raise ExecutionCancelledError("分析已由用户中断")
            if time.monotonic() >= self._runtime_deadline:
                raise TimeoutError(
                    f"复杂分析{current_phase}阶段达到运行时限"
                    f"（{current_phase_limit:.0f}s）"
                )

        # ① 拆解（同时承担复杂度判断，不再单独调用 plan 消耗一次 LLM）
        logger.info("[Complex] ① 拆解阶段: 判断复杂度并分解为子任务")
        _p("decomposing", "正在分析问题结构，拆解为独立子查询…")
        template_steps = self.template_definition.get("steps") or []
        current_phase = "拆解"
        current_phase_limit = decompose_limit_sec
        self._runtime_deadline = time.monotonic() + decompose_limit_sec
        if len(template_steps) > 1:
            plan_reason = "使用已审核模板的多步骤结构，并按本次问题重新解析条件"
            id_by_key = {
                str(step.get("logical_key") or index): index
                for index, step in enumerate(template_steps, start=1)
            }
            sub_tasks = [{
                "id": index,
                "query": f"{question}\n本步骤重点：{step.get('title') or f'步骤 {index}'}",
                "title": step.get("title") or f"步骤 {index}",
                "dependencies": [
                    id_by_key[str(item)] for item in step.get("dependencies") or []
                    if str(item) in id_by_key
                ],
                "execution": step.get("step_type") if step.get("step_type") in {"sql", "derived"} else "sql",
            } for index, step in enumerate(template_steps, start=1)]
        else:
            plan_reason = "根据问题结构判定为需要多步拆解"
            sub_tasks = self.decompose(question, context_str, ddl, matched_rules_text)
        _ensure_active()
        sub_tasks = self._normalize_sub_tasks(sub_tasks)
        # 多流向兜底拆分：若模型未按拆解铁律把并列流向拆开（仍合并成一个子任务），
        # 确定性拆成每流向一个子任务，避免单条超长 UNION SQL 导致 LLM 生成超时。
        # 模板步骤是人工审核的，不做自动拆分。
        if not template_steps:
            _split_tasks = split_multi_flow_subtasks(sub_tasks)
            if _split_tasks != sub_tasks:
                logger.info(
                    f"多流向兜底拆分：{len(sub_tasks)} 个子任务拆为 {len(_split_tasks)} 个"
                )
                sub_tasks = _split_tasks

        # 简单判定：拆解失败（fallback 原样返回整个问题）视为简单，交给常规 SQL 路径。
        is_fallback_single = (
            len(sub_tasks) == 1
            and str(sub_tasks[0].get("query") or "").strip() == str(question).strip()
        )
        if is_fallback_single:
            logger.info("问题未拆解出子任务（视为简单），降级到常规 SQL 路径")
            return {"mode": "simple"}

        logger.info(f"问题被判定为复杂: {plan_reason}，拆解为 {len(sub_tasks)} 个子任务")
        estimated = len(sub_tasks)
        _p("planned", f"判定为复杂问题（拆解为 {estimated} 个子查询）")
        _p("decomposed", f"已拆解为 {len(sub_tasks)} 个子任务：{', '.join(t['title'] for t in sub_tasks)}")
        _event("analysis_plan", {
            "mode": "complex",
            "summary": "已将问题拆分为可独立核验的业务步骤",
            "steps": [{
                "id": task["id"],
                "title": task.get("title") or f"步骤 {task['id']}",
                "detail": task.get("query") or "执行业务数据查询",
                "dependencies": task.get("dependencies") or [],
                "execution": task.get("execution") or "sql",
            } for task in sub_tasks],
        })

        # SQL 执行从拆解完成后独立计时，不再被规划/拆解阶段消耗。
        current_phase = "SQL 执行"
        current_phase_limit = runtime_limit_sec
        self._runtime_deadline = time.monotonic() + runtime_limit_sec

        # ③ 调度
        logger.info("[Complex] ③ 调度阶段: 拓扑排序")
        batches = self.dispatch(sub_tasks)
        batch_desc = [[t["title"] for t in b] for b in batches]
        logger.info(f"调度为 {len(batches)} 个批次: {batch_desc}")

        # ④ 执行（按批次，同批次并行）
        logger.info("[Complex] ④ 执行阶段")
        completed = {}
        global_timeout_reason = None

        def emit_subtask_result(result: dict):
            completed[result["id"]] = result
            sub_title = result.get("title", "")
            artifact_ref = None
            if result.get("clarification_required"):
                _p("subtask_done", f"子任务「{sub_title}」需要补充业务口径", {
                    "subtask_id": result["id"], "status": "clarification",
                })
            elif result.get("skipped"):
                _p("subtask_done", f"子任务「{sub_title}」已等待用户补充信息", {
                    "subtask_id": result["id"], "status": "skipped",
                })
            elif result.get("error"):
                _p("subtask_done", f"子任务「{sub_title}」未完成：{result['error']}", {
                    "subtask_id": result["id"], "status": "error",
                })
            else:
                _p("subtask_done", f"子任务「{sub_title}」执行完成", {
                    "subtask_id": result["id"], "status": "done",
                    "elapsed_time": result.get("elapsed_time"),
                })
                artifact_ref = _artifact(result)
            public_result = self._build_public_subtask_event(result)
            if artifact_ref:
                public_result["artifact_ref"] = artifact_ref
            _event("subtask_result", public_result)

        for batch_idx, batch in enumerate(batches):
            if _should_stop():
                raise ExecutionCancelledError("分析已由用户中断")
            if time.monotonic() >= self._runtime_deadline:
                global_timeout_reason = f"复杂分析达到总运行时限（{runtime_limit_sec:.0f}s）"
                break
            batch_titles = [t["title"] for t in batch]
            logger.info(f"  批次 {batch_idx + 1}/{len(batches)} 开始")
            _p("executing", f"正在执行批次 {batch_idx + 1}/{len(batches)}：{', '.join(batch_titles)}")

            sql_tasks = [t for t in batch if t.get("execution") != "derived" and not t.get("post_process")]
            derived_tasks = [t for t in batch if t.get("execution") == "derived" or t.get("post_process")]

            if sql_tasks:
                max_parallel = max(1, min(
                    len(sql_tasks), int(self.settings.get("analysis_max_parallel_sql", 3))
                ))
                subtask_timeout_sec = max(0.05, float(
                    self.settings.get("complex_subtask_timeout_sec", 120)
                ))
                batch_timeout_sec = max(0.05, float(
                    self.settings.get("complex_batch_timeout_sec", 150)
                ))
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_parallel)
                fut_map = {}
                cancel_events = {}
                task_states = {}
                state_lock = threading.Lock()
                worker_occupants = set()
                batch_started = time.monotonic()
                batch_deadline = min(
                    self._runtime_deadline,
                    batch_started + batch_timeout_sec,
                )

                def task_elapsed(future, now=None):
                    now = now or time.monotonic()
                    with state_lock:
                        started_at = task_states.get(future, {}).get("started_at")
                    return max(0.0, now - (started_at or batch_started))

                def submit_task(task):
                    dep_context = self._build_dependency_context(
                        task.get("dependencies") or [], completed
                    )
                    cancel_event = threading.Event()
                    state = {"started_at": None, "deadline": None}

                    def run_started_task():
                        started_at = time.monotonic()
                        task_deadline = min(
                            self._runtime_deadline,
                            batch_deadline,
                            started_at + subtask_timeout_sec,
                        )
                        with state_lock:
                            state["started_at"] = started_at
                            state["deadline"] = task_deadline
                        _event("subtask_started", {
                            "id": task["id"], "title": task.get("title"),
                            "dependencies": task.get("dependencies") or [],
                            "status": "running",
                        })
                        probe = lambda event=cancel_event, deadline=task_deadline: (
                            event.is_set() or _should_stop()
                            or time.monotonic() >= deadline
                        )
                        return self.execute_single_sub_task(
                            task, dep_context, _p, probe, task_deadline,
                        )

                    future = executor.submit(run_started_task)
                    fut_map[future] = task
                    cancel_events[future] = cancel_event
                    task_states[future] = state
                    worker_occupants.add(future)
                    return future

                waiting_tasks = list(sql_tasks)
                pending = set()

                def submit_available():
                    nonlocal waiting_tasks
                    finished_workers = {
                        future for future in worker_occupants if future.done()
                    }
                    worker_occupants.difference_update(finished_workers)
                    while (
                        waiting_tasks
                        and len(worker_occupants) < max_parallel
                        and time.monotonic() < batch_deadline
                        and time.monotonic() < self._runtime_deadline
                    ):
                        pending.add(submit_task(waiting_tasks.pop(0)))

                def timeout_result(task, reason, elapsed):
                    emit_subtask_result(self._failed_sub_task_result(task, reason, elapsed))

                def log_timeout(future, task, reason, now):
                    with state_lock:
                        state = dict(task_states.get(future) or {})
                    with self._subtask_runtime_lock:
                        runtime_state = dict(
                            self._subtask_runtime_state.get(task["id"]) or {}
                        )
                    phase_started = runtime_state.get("phase_started_monotonic")
                    started_at = state.get("started_at")
                    logger.error(
                        "complex_subtask_timeout_diagnostic",
                        analysis_run_id=self.analysis_run_id,
                        subtask_id=task["id"],
                        subtask_title=task.get("title"),
                        reason=reason,
                        task_started=started_at is not None,
                        total_elapsed_ms=(
                            round((now - started_at) * 1000)
                            if started_at is not None else 0
                        ),
                        queue_elapsed_ms=round((now - batch_started) * 1000),
                        last_phase=runtime_state.get("phase") or "unknown",
                        last_message=str(runtime_state.get("message") or "")[:500],
                        phase_elapsed_ms=(
                            round((now - phase_started) * 1000)
                            if isinstance(phase_started, (int, float)) else None
                        ),
                        configured_ddl_top_k=runtime_state.get("configured_ddl_top_k"),
                        prompt_chars=runtime_state.get("prompt_chars"),
                        ddl_chars=runtime_state.get("ddl_chars"),
                        matched_rule_count=runtime_state.get("matched_rule_count"),
                        future_running=future.running(),
                        future_cancelled=future.cancelled(),
                        batch_remaining_ms=round(max(0.0, batch_deadline - now) * 1000),
                        execution_remaining_ms=round(
                            max(0.0, self._runtime_deadline - now) * 1000
                        ),
                    )

                try:
                    submit_available()
                    while pending or waiting_tasks:
                        if _should_stop():
                            for future in pending:
                                cancel_events[future].set()
                                future.cancel()
                            raise ExecutionCancelledError("分析已由用户中断")

                        now = time.monotonic()
                        phase_deadline_reached = (
                            now >= batch_deadline or now >= self._runtime_deadline
                        )
                        timed_out = {
                            future for future in pending
                            if not future.done()
                            and task_states.get(future, {}).get("deadline") is not None
                            and now >= task_states[future]["deadline"]
                        }
                        if phase_deadline_reached:
                            timed_out = set(pending)

                        for future in timed_out:
                            pending.discard(future)
                            cancel_events[future].set()
                            future.cancel()
                            task = fut_map[future]
                            if now >= self._runtime_deadline:
                                reason = f"复杂分析达到总运行时限（{runtime_limit_sec:.0f}s）"
                                global_timeout_reason = reason
                            elif now >= batch_deadline:
                                reason = f"当前批次达到等待时限（{batch_timeout_sec:.0f}s）"
                            else:
                                reason = f"子任务达到运行时限（{subtask_timeout_sec:.0f}s）"
                            log_timeout(future, task, reason, now)
                            timeout_result(task, reason, task_elapsed(future, now))

                        if phase_deadline_reached and waiting_tasks:
                            if now >= self._runtime_deadline:
                                global_timeout_reason = (
                                    f"复杂分析达到总运行时限（{runtime_limit_sec:.0f}s）"
                                )
                            reason = (
                                global_timeout_reason
                                if global_timeout_reason
                                else f"当前批次达到等待时限（{batch_timeout_sec:.0f}s）"
                            )
                            for task in waiting_tasks:
                                logger.error(
                                    "complex_subtask_timeout_diagnostic",
                                    analysis_run_id=self.analysis_run_id,
                                    subtask_id=task["id"],
                                    subtask_title=task.get("title"),
                                    reason=reason,
                                    task_started=False,
                                    total_elapsed_ms=0,
                                    queue_elapsed_ms=round((now - batch_started) * 1000),
                                    last_phase="waiting_for_worker",
                                    future_running=False,
                                    future_cancelled=False,
                                    batch_remaining_ms=round(
                                        max(0.0, batch_deadline - now) * 1000
                                    ),
                                    execution_remaining_ms=round(
                                        max(0.0, self._runtime_deadline - now) * 1000
                                    ),
                                )
                                timeout_result(task, reason, now - batch_started)
                            waiting_tasks = []

                        if not pending and not waiting_tasks:
                            break

                        active_deadlines = [
                            task_states.get(future, {}).get("deadline")
                            for future in pending
                            if task_states.get(future, {}).get("deadline") is not None
                        ]
                        next_deadline = min([batch_deadline, self._runtime_deadline, *active_deadlines])
                        wait_targets = pending or {
                            future for future in worker_occupants if not future.done()
                        }
                        done, _ = concurrent.futures.wait(
                            wait_targets,
                            timeout=min(0.25, max(0.0, next_deadline - time.monotonic())),
                            return_when=concurrent.futures.FIRST_COMPLETED,
                        )
                        for future in done & pending:
                            pending.discard(future)
                            task = fut_map[future]
                            try:
                                result = future.result()
                            except ExecutionCancelledError:
                                if _should_stop():
                                    raise
                                result = self._failed_sub_task_result(
                                    task, "子任务已取消或超时", task_elapsed(future),
                                )
                            except Exception as exc:
                                logger.exception("complex_subtask_failed", subtask_id=task["id"])
                                result = self._failed_sub_task_result(
                                    task, f"子任务执行异常：{type(exc).__name__}",
                                    task_elapsed(future),
                                )
                            emit_subtask_result(result)
                        submit_available()
                finally:
                    for future, cancel_event in cancel_events.items():
                        if not future.done():
                            cancel_event.set()
                            future.cancel()
                    # Never let a stuck worker hold the request open. The LLM
                    # client timeout and cancellation probe bound its cleanup.
                    lingering = [future for future in fut_map if future.running()]
                    if lingering:
                        logger.warning(
                            "complex_batch_workers_still_running_after_cancel",
                            analysis_run_id=self.analysis_run_id,
                            batch_index=batch_idx + 1,
                            lingering_count=len(lingering),
                            subtask_ids=[fut_map[future]["id"] for future in lingering],
                        )
                    executor.shutdown(wait=False, cancel_futures=True)

                if global_timeout_reason:
                    break

            clarification_result = next(
                (item for item in completed.values() if item.get("clarification_required")),
                None,
            )
            if clarification_result:
                reason = "等待用户补充业务口径后再执行"
                for task in sub_tasks:
                    if task["id"] not in completed:
                        emit_subtask_result(self._skipped_sub_task_result(task, reason))
                break

            for t in derived_tasks:
                if _should_stop():
                    raise ExecutionCancelledError("分析已由用户中断")
                if time.monotonic() >= self._runtime_deadline:
                    global_timeout_reason = f"复杂分析达到总运行时限（{runtime_limit_sec:.0f}s）"
                    break
                _event("subtask_started", {
                    "id": t["id"], "title": t.get("title"),
                    "dependencies": t.get("dependencies") or [], "status": "running",
                })
                result = self._compute_derived_sub_task(t, completed)
                emit_subtask_result(result)

            if global_timeout_reason:
                break

        # Preserve every completed result and explicitly close all remaining
        # steps, so one timeout cannot prevent the batch from being delivered.
        if global_timeout_reason:
            for task in sub_tasks:
                if task["id"] in completed:
                    continue
                emit_subtask_result(self._failed_sub_task_result(
                    task, f"未执行：{global_timeout_reason}", time.time() - pipeline_start,
                ))

        all_results = [completed[t["id"]] for t in sub_tasks if t["id"] in completed]

        # ⑤ 验证
        if _should_stop():
            raise ExecutionCancelledError("分析已由用户中断")
        logger.info("[Complex] ⑤ 验证阶段")
        self.verify_and_retry(all_results)

        # ⑥ 构建深度思考
        logger.info("[Complex] ⑥ 构建深度思考报告")
        _p("summarizing", "正在汇总深度思考报告…")
        thought_process = self._generate_thought_process(
            question=question,
            plan_reason=plan_reason,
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
            "partial": any(bool(result.get("error")) for result in all_results),
            "clarification_required": any(
                bool(result.get("clarification_required")) for result in all_results
            ),
            "clarification_message": next((
                result.get("clarification_message")
                for result in all_results
                if result.get("clarification_required") and result.get("clarification_message")
            ), None),
            "timeout_reason": global_timeout_reason,
            "plan_reason": plan_reason,
            "token_usage": self.token_usage,
        }

    def _build_public_subtask_event(self, result: dict) -> dict:
        """A bounded, SQL-free payload for the in-flight analysis card."""
        data = result.get("data") or []
        max_limit = self.settings.get("max_limit", 500)
        return {
            "id": result.get("id"),
            "title": result.get("title") or f"步骤 {result.get('id', '')}",
            "query": result.get("query") or "",
            "dependencies": result.get("dependencies") or [],
            "execution": result.get("execution") or "sql",
            "status": (
                "clarification" if result.get("clarification_required")
                else "skipped" if result.get("skipped")
                else "error" if result.get("error")
                else "done"
            ),
            # Database exceptions can contain physical identifiers.  Keep the
            # stream useful without exposing those implementation details.
            "error": "该分析步骤未完成。" if result.get("error") else None,
            "clarification_required": bool(result.get("clarification_required")),
            "clarification_message": result.get("clarification_message"),
            "skip_reason": result.get("skip_reason"),
            "data_preview": data[:20],
            "row_count": len(data),
            "elapsed_time": result.get("elapsed_time"),
            "logic_plan": build_business_logic_plan(result.get("query") or "", result.get("sql"), self.dialect),
            "verification": build_result_verification(data, result.get("sql"), max_limit),
        }
