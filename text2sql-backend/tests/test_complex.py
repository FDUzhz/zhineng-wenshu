"""
测试复杂查询引擎：拓扑排序、调度逻辑（纯逻辑，不调 LLM）。
"""
import time
import pytest
from unittest.mock import MagicMock
from routers.complex_engine import ComplexQueryEngine


class TestDispatchTopology:
    """拓扑排序（调度）逻辑测试。"""

    def test_single_task_no_deps(self):
        """单个无依赖任务应放入批次 0。"""
        tasks = [{"id": 1, "title": "任务A", "dependencies": []}]
        engine = _make_engine()
        batches = engine.dispatch(tasks)
        assert len(batches) == 1
        assert len(batches[0]) == 1
        assert batches[0][0]["id"] == 1

    def test_two_independent_tasks_same_batch(self):
        """两个无依赖任务应在同一批次。"""
        tasks = [
            {"id": 1, "title": "任务A", "dependencies": []},
            {"id": 2, "title": "任务B", "dependencies": []},
        ]
        engine = _make_engine()
        batches = engine.dispatch(tasks)
        assert len(batches) == 1
        assert len(batches[0]) == 2

    def test_chain_dependency_separate_batches(self):
        """链式依赖 A→B→C 应在三个不同批次。"""
        tasks = [
            {"id": 1, "title": "任务A", "dependencies": []},
            {"id": 2, "title": "任务B", "dependencies": [1]},
            {"id": 3, "title": "任务C", "dependencies": [2]},
        ]
        engine = _make_engine()
        batches = engine.dispatch(tasks)
        assert len(batches) == 3
        assert batches[0][0]["id"] == 1
        assert batches[1][0]["id"] == 2
        assert batches[2][0]["id"] == 3

    def test_diamond_dependency(self):
        """菱形依赖 A→B, A→C, B+C→D 应有 3 层批次。"""
        tasks = [
            {"id": 1, "title": "任务A", "dependencies": []},
            {"id": 2, "title": "任务B", "dependencies": [1]},
            {"id": 3, "title": "任务C", "dependencies": [1]},
            {"id": 4, "title": "任务D", "dependencies": [2, 3]},
        ]
        engine = _make_engine()
        batches = engine.dispatch(tasks)
        assert len(batches) == 3
        assert {t["id"] for t in batches[0]} == {1}
        assert {t["id"] for t in batches[1]} == {2, 3}
        assert {t["id"] for t in batches[2]} == {4}

    def test_out_of_order_ids(self):
        """任务 id 乱序传入，调度结果应按拓扑序正确分组。"""
        tasks = [
            {"id": 5, "title": "任务E", "dependencies": [3]},
            {"id": 1, "title": "任务A", "dependencies": []},
            {"id": 3, "title": "任务C", "dependencies": [1]},
        ]
        engine = _make_engine()
        batches = engine.dispatch(tasks)
        assert batches[0][0]["id"] == 1
        assert batches[1][0]["id"] == 3
        assert batches[2][0]["id"] == 5

    def test_empty_batch_is_none(self):
        """空任务列表应返回空批次列表。"""
        engine = _make_engine()
        batches = engine.dispatch([])
        assert batches == []


def test_plan_uses_dedicated_planner_model():
    main_client = MagicMock()
    planner_client = MagicMock()
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content=(
        '{"is_complex": false, "reason": "单条 SQL 可完成", "estimated_sub_queries": 1}'
    )))]
    planner_client.chat.completions.create.return_value = response

    engine = ComplexQueryEngine(
        tenant_vn=None,
        llm_client=main_client,
        llm_model="main-model",
        planner_llm_client=planner_client,
        planner_llm_model="fast-planner-model",
        tenant_settings={},
        dialect="sqlite",
        isolation_customer_id=None,
        tenant_id="test",
        username="test",
        active_db_name="test",
        selected_llm_id="test",
    )

    result = engine.plan("统计本月订单数")

    assert result["is_complex"] is False
    planner_client.chat.completions.create.assert_called_once()
    assert planner_client.chat.completions.create.call_args.kwargs["model"] == "fast-planner-model"
    assert planner_client.chat.completions.create.call_args.kwargs["timeout"] == 100
    main_client.chat.completions.create.assert_not_called()


def test_decompose_uses_dedicated_planner_model():
    main_client = MagicMock()
    planner_client = MagicMock()
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content=(
        '[{"id": 1, "query": "查询入库", "dependencies": [], '
        '"title": "入库", "execution": "sql"}]'
    )))]
    planner_client.chat.completions.create.return_value = response
    engine = ComplexQueryEngine(
        tenant_vn=None,
        llm_client=main_client,
        llm_model="main-model",
        planner_llm_client=planner_client,
        planner_llm_model="fast-planner-model",
        tenant_settings={},
        dialect="sqlite",
        isolation_customer_id=None,
        tenant_id="test",
        username="test",
        active_db_name="test",
        selected_llm_id="test",
    )

    tasks = engine.decompose("查询入库")

    assert tasks[0]["title"] == "入库"
    planner_client.chat.completions.create.assert_called_once()
    assert planner_client.chat.completions.create.call_args.kwargs["model"] == "fast-planner-model"
    main_client.chat.completions.create.assert_not_called()


def test_complex_llm_call_uses_remaining_phase_budget():
    client = MagicMock()
    response = MagicMock()
    response.choices = [MagicMock(message=MagicMock(content="{}"))]
    client.chat.completions.create.return_value = response
    engine = _make_engine(settings={"llm_timeout_sec": 100})
    engine.client = client
    engine._runtime_deadline = time.monotonic() + 1

    engine._call_llm("测试")

    request_timeout = client.chat.completions.create.call_args.kwargs["timeout"]
    assert 0 < request_timeout <= 1


def test_parallel_batch_timeout_preserves_completed_results(monkeypatch):
    """A stuck sibling must not block successful subtask delivery."""
    engine = _make_engine(settings={
        "analysis_max_runtime_sec": 2,
        "analysis_max_parallel_sql": 3,
        "complex_subtask_timeout_sec": 0.05,
        "complex_batch_timeout_sec": 0.2,
    })
    tasks = [
        {"id": 1, "title": "快速任务A", "query": "A", "dependencies": [], "execution": "sql"},
        {"id": 2, "title": "卡住任务B", "query": "B", "dependencies": [], "execution": "sql"},
        {"id": 3, "title": "快速任务C", "query": "C", "dependencies": [], "execution": "sql"},
    ]
    monkeypatch.setattr(engine, "plan", lambda *_: {
        "is_complex": True, "reason": "测试并行超时", "estimated_sub_queries": 3,
    })
    monkeypatch.setattr(engine, "decompose", lambda *_: tasks)

    def execute(task, dependency_context="", on_progress=None, cancellation_probe=None,
                deadline_monotonic=None):
        if task["id"] == 2:
            time.sleep(0.25)
        else:
            time.sleep(0.01)
        return {
            "id": task["id"], "query": task["query"], "title": task["title"],
            "dependencies": [], "execution": "sql", "sql": "SELECT 1",
            "data": [{"value": task["id"]}], "chart_suggestion": "table",
            "error": None, "elapsed_time": 0.01, "token_usage": {}, "timings": [],
            "thought_process": "", "sql_generation_prompt": "", "matched_rules": [],
        }

    monkeypatch.setattr(engine, "execute_single_sub_task", execute)
    events = []
    started = time.monotonic()
    result = engine.run("测试复杂问题", on_event=lambda kind, payload: events.append((kind, payload)))
    elapsed = time.monotonic() - started

    by_id = {item.id: item for item in result["sub_results"]}
    assert elapsed < 0.2
    assert by_id[1].error is None
    assert by_id[3].error is None
    assert "运行时限" in by_id[2].error
    assert result["partial"] is True
    assert len([event for event in events if event[0] == "subtask_result"]) == 3


def test_planning_and_decomposition_do_not_consume_execution_budget(monkeypatch):
    engine = _make_engine(settings={
        "complex_planner_timeout_sec": 0.2,
        "complex_decompose_timeout_sec": 0.2,
        "analysis_max_runtime_sec": 0.08,
        "analysis_max_parallel_sql": 1,
        "complex_subtask_timeout_sec": 0.07,
        "complex_batch_timeout_sec": 0.07,
    })
    task = {"id": 1, "title": "SQL任务", "query": "A", "dependencies": [], "execution": "sql"}

    def slow_plan(*_):
        time.sleep(0.04)
        return {"is_complex": True, "reason": "测试", "estimated_sub_queries": 1}

    def slow_decompose(*_):
        time.sleep(0.04)
        return [task]

    def execute(item, dependency_context="", on_progress=None, cancellation_probe=None,
                deadline_monotonic=None):
        time.sleep(0.02)
        return {
            "id": item["id"], "query": item["query"], "title": item["title"],
            "dependencies": [], "execution": "sql", "sql": "SELECT 1",
            "data": [{"value": 1}], "chart_suggestion": "table", "error": None,
            "elapsed_time": 0.02, "token_usage": {}, "timings": [],
            "thought_process": "", "sql_generation_prompt": "", "matched_rules": [],
        }

    monkeypatch.setattr(engine, "plan", slow_plan)
    monkeypatch.setattr(engine, "decompose", slow_decompose)
    monkeypatch.setattr(engine, "execute_single_sub_task", execute)

    result = engine.run("测试复杂问题")

    assert result["sub_results"][0].error is None


def test_queued_subtask_budget_starts_when_worker_starts(monkeypatch):
    """A second wave must not spend its timeout while waiting for a worker."""
    engine = _make_engine(settings={
        "analysis_max_runtime_sec": 0.5,
        "analysis_max_parallel_sql": 1,
        "complex_subtask_timeout_sec": 0.08,
        "complex_batch_timeout_sec": 0.3,
    })
    tasks = [
        {"id": 1, "title": "第一批", "query": "A", "dependencies": [], "execution": "sql"},
        {"id": 2, "title": "第二批", "query": "B", "dependencies": [], "execution": "sql"},
    ]
    monkeypatch.setattr(engine, "plan", lambda *_: {
        "is_complex": True, "reason": "测试队列计时", "estimated_sub_queries": 2,
    })
    monkeypatch.setattr(engine, "decompose", lambda *_: tasks)
    starts = {}
    deadlines = {}

    def execute(task, dependency_context="", on_progress=None, cancellation_probe=None,
                deadline_monotonic=None):
        starts[task["id"]] = time.monotonic()
        deadlines[task["id"]] = deadline_monotonic
        time.sleep(0.05)
        return {
            "id": task["id"], "query": task["query"], "title": task["title"],
            "dependencies": [], "execution": "sql", "sql": "SELECT 1",
            "data": [{"value": task["id"]}], "chart_suggestion": "table",
            "error": None, "elapsed_time": 0.05, "token_usage": {}, "timings": [],
            "thought_process": "", "sql_generation_prompt": "", "matched_rules": [],
        }

    monkeypatch.setattr(engine, "execute_single_sub_task", execute)

    result = engine.run("测试复杂问题")

    by_id = {item.id: item for item in result["sub_results"]}
    assert by_id[1].error is None
    assert by_id[2].error is None
    assert starts[2] >= starts[1] + 0.04
    assert deadlines[2] - starts[2] >= 0.07


def test_subtask_uses_configured_ddl_count_and_disables_optional_review(monkeypatch):
    tenant_vn = MagicMock()
    tenant_vn.ddl_collection = None
    tenant_vn.get_related_ddl.return_value = """CREATE TABLE one (id INT);
CREATE TABLE two (id INT);
CREATE TABLE three (id INT);"""
    tenant_vn.get_related_documentation.return_value = []
    engine = _make_engine(settings={
        "rag_ddl_top_k": 2,
        "analysis_llm_sql_review_enabled": False,
        "llm_timeout_sec": 100,
        "timeout": 30,
    })
    engine.tenant_vn = tenant_vn
    engine._ddl_corpus_cache = []
    engine._keyword_docs_cache = []
    captured = {}

    def fake_pipeline(**kwargs):
        captured.update(kwargs)
        return {
            "sql": "SELECT 1", "data": [{"value": 1}],
            "chart_suggestion": "table", "thought_process": "", "error": None,
            "token_usage": {}, "timings": [],
        }

    monkeypatch.setattr("routers.complex_engine.run_sql_generation_pipeline", fake_pipeline)
    deadline = time.monotonic() + 10
    result = engine.execute_single_sub_task(
        {"id": 1, "title": "配置召回", "query": "查询", "dependencies": [], "execution": "sql"},
        deadline_monotonic=deadline,
    )

    assert result["error"] is None
    assert captured["enable_llm_review"] is False
    assert captured["deadline_monotonic"] == deadline
    assert captured["ddl"].count("CREATE TABLE") == 2


def test_subtask_converts_pipeline_clarify_to_structured_state(monkeypatch):
    tenant_vn = MagicMock()
    tenant_vn.ddl_collection = None
    tenant_vn.get_related_ddl.return_value = "CREATE TABLE activity (id INT);"
    tenant_vn.get_related_documentation.return_value = []
    engine = _make_engine(settings={"rag_ddl_top_k": 1, "timeout": 30})
    engine.tenant_vn = tenant_vn
    engine._ddl_corpus_cache = []
    engine._keyword_docs_cache = []

    monkeypatch.setattr("routers.complex_engine.run_sql_generation_pipeline", lambda **_: {
        "sql": None,
        "data": [],
        "chart_suggestion": "text_only",
        "thought_process": "",
        "error": None,
        "is_pseudo_sql": True,
        "pseudo_type": "clarify",
        "pseudo_message": "请明确转化口径。",
        "token_usage": {},
        "timings": [],
    })

    result = engine.execute_single_sub_task({
        "id": 1, "title": "转化率", "query": "查询转化率", "dependencies": [], "execution": "sql",
    })

    assert result["clarification_required"] is True
    assert result["clarification_message"] == "请明确转化口径。"
    assert result["error"] is None


def _make_engine(settings=None):
    """构造一个最小化的 ComplexQueryEngine 实例用于调度测试。"""
    return ComplexQueryEngine(
        tenant_vn=None,
        llm_client=None,
        llm_model="test",
        tenant_settings=settings or {},
        dialect="sqlite",
        isolation_customer_id=None,
        tenant_id="test",
        username="test",
        active_db_name="test",
        selected_llm_id="test",
    )


# ==========================================================================
# P0-1 / P0-3：复杂度预筛 + 合并 plan 到 decompose
# ==========================================================================

def test_heuristic_is_simple_classification():
    """明显单条查询 → True；含并列/多指标信号 → False（保守交给拆解判定）。"""
    from routers.complex_engine import heuristic_is_simple

    assert heuristic_is_simple("本月订单总数是多少？") is True
    assert heuristic_is_simple("查询会员张三的积分余额") is True
    assert heuristic_is_simple("本月入库数量") is True

    # 多指标（两个"多少"）
    assert heuristic_is_simple("本月活跃会员数是多少？活跃率是多少？") is False
    # 并列连接词
    assert heuristic_is_simple("本月新增会员和流失会员分别有多少") is False
    # 顿号分隔多个对象
    assert heuristic_is_simple("各产品的入库、出库、调拨数量汇总") is False
    # 域术语 + 指标词，保守按"可能复杂"处理
    assert heuristic_is_simple("本月活跃会员数是多少？") is False
    # 空输入
    assert heuristic_is_simple("") is False


def test_run_skips_plan_and_treats_decompose_fallback_as_simple(monkeypatch):
    """run() 不再调用 plan()；decompose 原样返回问题时按简单处理。"""
    engine = _make_engine(settings={"analysis_max_runtime_sec": 10})
    question = "统计本月订单数"
    plan_calls = []
    monkeypatch.setattr(engine, "plan", lambda *_: plan_calls.append(1) or {
        "is_complex": True, "reason": "不应被调用", "estimated_sub_queries": 1,
    })
    monkeypatch.setattr(engine, "decompose", lambda *_: [{
        "id": 1, "query": question, "dependencies": [], "title": "综合查询", "execution": "sql",
    }])

    result = engine.run(question)

    assert result["mode"] == "simple"
    assert plan_calls == []  # plan 已并入 decompose，不再消耗一次 LLM


def test_subtask_passes_preferred_tables_as_supplemental(monkeypatch):
    """上游精选的 preferred_table_names 应传入子任务 DDL 召回的补充表。"""
    from routers import complex_engine as ce

    tenant_vn = MagicMock()
    tenant_vn.get_related_ddl.return_value = "CREATE TABLE one (id INT); CREATE TABLE two (id INT);"
    tenant_vn.get_related_documentation.return_value = []
    engine = _make_engine(settings={
        "rag_ddl_top_k": 3,
        "analysis_llm_sql_review_enabled": False,
        "llm_timeout_sec": 100,
        "timeout": 30,
    })
    engine.tenant_vn = tenant_vn
    engine.preferred_table_names = {"pref_a", "pref_b"}
    engine._ddl_corpus_cache = ["CREATE TABLE pref_a (id INT);"]
    engine._keyword_docs_cache = []

    supplemental_calls = []

    def fake_hybrid(
        query, vector_ddl, ddl_corpus, max_items=8,
        supplemental_table_names=None, required_table_names=None,
    ):
        supplemental_calls.append(set(supplemental_table_names or set()))
        return vector_ddl or "CREATE TABLE one (id INT);"

    monkeypatch.setattr(ce, "hybrid_retrieve_ddl", fake_hybrid)
    monkeypatch.setattr(ce, "run_sql_generation_pipeline", lambda **kwargs: {
        "sql": "SELECT 1", "data": [], "chart_suggestion": "table",
        "thought_process": "", "error": None, "token_usage": {}, "timings": [],
    })

    engine.execute_single_sub_task(
        {"id": 1, "title": "t", "query": "查询", "dependencies": [], "execution": "sql"}
    )

    assert any({"pref_a", "pref_b"} <= (call or set()) for call in supplemental_calls)


def test_subtask_prompt_uses_ddl_after_preferred_table_supplement(monkeypatch):
    """补表后的 DDL 必须进入生成提示，不能只供后续技术校验使用。"""
    from routers import complex_engine as ce

    tenant_vn = MagicMock()
    tenant_vn.get_related_ddl.return_value = "CREATE TABLE initial_table (id INT);"
    tenant_vn.get_related_documentation.return_value = []
    engine = _make_engine(settings={"rag_ddl_top_k": 8, "analysis_llm_sql_review_enabled": False})
    engine.tenant_vn = tenant_vn
    engine.preferred_table_names = {"required_table"}
    engine._ddl_corpus_cache = ["CREATE TABLE required_table (id INT);"]
    engine._keyword_docs_cache = []

    def fake_hybrid(
        query, vector_ddl, ddl_corpus, max_items=8,
        supplemental_table_names=None, required_table_names=None,
    ):
        if supplemental_table_names:
            return "CREATE TABLE required_table (id INT);"
        return "CREATE TABLE initial_table (id INT);"

    captured = {}
    monkeypatch.setattr(ce, "hybrid_retrieve_ddl", fake_hybrid)
    monkeypatch.setattr(ce, "run_sql_generation_pipeline", lambda **kwargs: captured.update(kwargs) or {
        "sql": "SELECT 1", "data": [], "chart_suggestion": "table",
        "thought_process": "", "error": None, "token_usage": {}, "timings": [],
    })

    engine.execute_single_sub_task(
        {"id": 1, "title": "t", "query": "查询", "dependencies": [], "execution": "sql"}
    )

    assert "required_table" in captured["full_prompt"]
    assert "initial_table" not in captured["full_prompt"]


# ==========================================================================
# 多流向子任务兜底拆分
# ==========================================================================

def test_split_multi_flow_subtasks_splits_contiguous_enumeration():
    """并列流向（连续枚举）应按每个流向拆成独立子任务。"""
    from routers.complex_engine import split_multi_flow_subtasks

    tasks = [{
        "id": 1, "query": "以渠道商为维度统计入库、出库、调入、调出、退入、退出数量",
        "dependencies": [], "title": "动销指标", "execution": "sql",
    }]
    out = split_multi_flow_subtasks(tasks)

    assert [t["query"] for t in out] == [
        "以渠道商为维度统计入库数量",
        "以渠道商为维度统计出库数量",
        "以渠道商为维度统计调入数量",
        "以渠道商为维度统计调出数量",
        "以渠道商为维度统计退入数量",
        "以渠道商为维度统计退出数量",
    ]
    assert all(t["dependencies"] == [] and t["execution"] == "sql" for t in out)


def test_split_multi_flow_subtasks_handles_measure_words_and_adjacent():
    """相邻流向（"调入调出"）与前一流向量词（"入库量和出库量"）也应拆分。"""
    from routers.complex_engine import split_multi_flow_subtasks

    for query, expected in [
        ("统计调入调出及退换货量", ["统计调入货量", "统计调出货量", "统计退换货量"]),
        ("本月入库量和出库量", ["本月入库量", "本月出库量"]),
    ]:
        out = split_multi_flow_subtasks(
            [{"id": 1, "query": query, "dependencies": [], "title": "t", "execution": "sql"}]
        )
        assert [t["query"] for t in out] == expected, query


def test_split_multi_flow_subtasks_keeps_single_flow_untouched():
    """单流向 / 非连续枚举不应被确定性拆分。"""
    from routers.complex_engine import split_multi_flow_subtasks

    for query in [
        "本月入库数量",
        "按渠道商统计入库量，并按区域统计出库量",  # 两个分句，非连续枚举
    ]:
        tasks = [{"id": 1, "query": query, "dependencies": [], "title": "t", "execution": "sql"}]
        assert split_multi_flow_subtasks(tasks) == tasks, query


def test_run_splits_multi_flow_fallback_before_simple_check(monkeypatch):
    """拆解 fallback 返回多流向问题时，兜底拆分应先于"简单判定"生效。"""
    engine = _make_engine(settings={"analysis_max_runtime_sec": 10})
    question = "以渠道商为维度统计入库、出库数量"
    monkeypatch.setattr(engine, "decompose", lambda *_: [{
        "id": 1, "query": question, "dependencies": [], "title": "综合查询", "execution": "sql",
    }])

    executed_queries = {}

    def fake_execute(task, dependency_context="", on_progress=None, cancellation_probe=None,
                     deadline_monotonic=None):
        executed_queries[task["id"]] = task["query"]
        return {
            "id": task["id"], "query": task["query"], "title": task.get("title") or str(task["id"]),
            "dependencies": [], "execution": "sql", "sql": "SELECT 1", "data": [{"v": 1}],
            "chart_suggestion": "table", "error": None, "elapsed_time": 0.01, "token_usage": {},
            "timings": [], "thought_process": "", "sql_generation_prompt": "", "matched_rules": [],
        }

    monkeypatch.setattr(engine, "execute_single_sub_task", fake_execute)

    result = engine.run(question)

    assert result["mode"] == "complex"
    assert set(executed_queries.values()) == {
        "以渠道商为维度统计入库数量",
        "以渠道商为维度统计出库数量",
    }


def test_complex_run_propagates_clarification_and_skips_dependents(monkeypatch):
    """A SQL CLARIFY response is a user-input state, not a failed query."""
    engine = _make_engine(settings={"analysis_max_runtime_sec": 10})
    tasks = [
        {"id": 1, "title": "查询转化明细", "query": "查询转化明细", "dependencies": [], "execution": "sql"},
        {"id": 2, "title": "计算转化率", "query": "计算转化率", "dependencies": [1], "execution": "derived"},
    ]
    monkeypatch.setattr(engine, "decompose", lambda *_: tasks)

    def request_clarification(task, *_, **__):
        return {
            "id": task["id"], "query": task["query"], "title": task["title"],
            "dependencies": [], "execution": "sql", "sql": None, "data": [],
            "chart_suggestion": "text_only", "error": None,
            "clarification_required": True,
            "clarification_message": "请明确实际转化比例的分子和分母。",
            "elapsed_time": 0.01, "token_usage": {}, "timings": [],
            "thought_process": "", "sql_generation_prompt": "prompt", "matched_rules": [],
        }

    monkeypatch.setattr(engine, "execute_single_sub_task", request_clarification)

    result = engine.run("按会员等级计算活动实际转化比例")

    assert result["clarification_required"] is True
    assert result["clarification_message"] == "请明确实际转化比例的分子和分母。"
    by_id = {item.id: item for item in result["sub_results"]}
    assert by_id[1].clarification_required is True
    assert by_id[1].error is None
    assert by_id[2].skipped is True
    assert by_id[2].error is None
