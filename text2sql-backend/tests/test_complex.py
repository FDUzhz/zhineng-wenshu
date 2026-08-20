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
