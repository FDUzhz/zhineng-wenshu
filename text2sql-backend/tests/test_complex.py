"""
测试复杂查询引擎：拓扑排序、调度逻辑（纯逻辑，不调 LLM）。
"""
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
    main_client.chat.completions.create.assert_not_called()


def _make_engine():
    """构造一个最小化的 ComplexQueryEngine 实例用于调度测试。"""
    return ComplexQueryEngine(
        tenant_vn=None,
        llm_client=None,
        llm_model="test",
        tenant_settings={},
        dialect="sqlite",
        isolation_customer_id=None,
        tenant_id="test",
        username="test",
        active_db_name="test",
        selected_llm_id="test",
    )
