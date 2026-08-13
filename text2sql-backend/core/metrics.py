"""
应用指标收集与暴露模块。

提供 Prometheus 兼容格式的指标暴露，含：
- SQL 生成耗时直方图
- SQL 生成重试轮次计数器
- 缓存命中率 gauge
- LLM 调用失败计数器
- 深度健康检查端点（DB + LLM 连通性）

设计为不依赖 prometheus_client 库的轻量实现，
指标存储在内存中（最近 1000 条记录）。
"""

import time
from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from sqlalchemy import text

from core.db import SessionLocal
from core.state import app_state
from services.analysis.telemetry import prometheus_lines

router = APIRouter()

# 内存指标存储
# sql_generation_duration_seconds: 保留最近 1000 条耗时记录，用于计算平均值
# sql_generation_rounds_total: {"轮次数": 计数} 累计计数器
# cache_hit_total / cache_miss_total: 缓存命中/未命中累加器
# llm_call_errors_total: {"模型名": 错误次数} 按模型分组的错误计数器
_metrics_store: dict[str, list] = {
    "sql_generation_duration_seconds": [],
    "sql_generation_rounds_total": {},
    "cache_hit_total": 0,
    "cache_miss_total": 0,
    "llm_call_errors_total": {},
}


def record_sql_generation_duration(seconds: float):
    """
    记录一次 SQL 生成管线的耗时。

    保留最近 1000 条记录，超过时自动淘汰最旧记录。
    """
    _metrics_store["sql_generation_duration_seconds"].append(seconds)
    if len(_metrics_store["sql_generation_duration_seconds"]) > 1000:
        _metrics_store["sql_generation_duration_seconds"] = _metrics_store["sql_generation_duration_seconds"][-1000:]


def record_sql_generation_rounds(rounds: int):
    """
    记录一次 SQL 生成的重试轮次数。

    按轮次数分组计数，用于观察"几轮内能生成可执行 SQL"的分布。
    """
    key = str(rounds)
    _metrics_store["sql_generation_rounds_total"][key] = _metrics_store["sql_generation_rounds_total"].get(key, 0) + 1


def record_cache_hit():
    """记录一次缓存命中。"""
    _metrics_store["cache_hit_total"] += 1


def record_cache_miss():
    """记录一次缓存未命中。"""
    _metrics_store["cache_miss_total"] += 1


def record_llm_error(model: str):
    """
    记录一次 LLM 调用失败。

    Args:
        model: 发生错误的 LLM 模型名称
    """
    _metrics_store["llm_call_errors_total"][model] = _metrics_store["llm_call_errors_total"].get(model, 0) + 1


@router.get("/api/health/live")
def liveness_check():
    """Cheap process liveness probe; never calls the database or LLM."""
    return {"status": "alive"}


@router.get("/api/health/ready")
def readiness_check():
    """Load-balancer readiness probe limited to the required database."""
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ready", "checks": {"database": "ok"}}
    except Exception:
        return PlainTextResponse("database unavailable", status_code=503)


@router.get("/api/health")
def health_check():
    """
    深度健康检查端点。

    检查数据库连接（执行 SELECT 1）和 LLM API 连通性，
    返回各组件状态。

    Returns:
        dict: {"status": "healthy"|"degraded", "checks": {"database": "ok"|"fail", "llm_api": "ok"|"fail"}}
    """
    db_ok = False
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        db_ok = True
    except Exception:
        pass

    llm_ok = False
    try:
        from openai import OpenAI
        client = app_state.client
        client.models.list()
        llm_ok = True
    except Exception:
        pass

    status = "healthy" if db_ok else "degraded"
    return {
        "status": status,
        "checks": {
            "database": "ok" if db_ok else "fail",
            "llm_api": "ok" if llm_ok else "fail",
        },
    }


@router.get("/metrics")
def get_metrics():
    """
    Prometheus 兼容格式的应用指标端点。

    返回包含 HELP/TYPE/数据行的文本格式响应，
    可用 Prometheus 或兼容的监控系统定期抓取。

    暴露的指标：
    - sql_generation_duration_seconds (summary): SQL 生成耗时分布
    - sql_generation_rounds_total (counter): 按轮次的生成计数器
    - cache_hit_total / cache_miss_total (counter): 缓存命中/未命中数
    - cache_hit_ratio (gauge): 缓存命中率
    - llm_call_errors_total (counter): 按模型的 LLM 错误计数
    """
    lines = []
    now_ms = int(time.time() * 1000)

    # SQL generation duration histogram summary
    durations = _metrics_store["sql_generation_duration_seconds"]
    if durations:
        avg_duration = sum(durations) / len(durations)
        lines.append(f"# HELP sql_generation_duration_seconds SQL生成耗时")
        lines.append(f"# TYPE sql_generation_duration_seconds summary")
        lines.append(f"sql_generation_duration_seconds_avg {avg_duration:.4f} {now_ms}")
        lines.append(f"sql_generation_duration_seconds_count {len(durations)} {now_ms}")

    # SQL rounds counter
    lines.append(f"# HELP sql_generation_rounds_total SQL生成重试轮次")
    lines.append(f"# TYPE sql_generation_rounds_total counter")
    for round_key, count in _metrics_store["sql_generation_rounds_total"].items():
        lines.append(f'sql_generation_rounds_total{{rounds="{round_key}"}} {count} {now_ms}')

    # Cache hit ratio
    hit = _metrics_store["cache_hit_total"]
    miss = _metrics_store["cache_miss_total"]
    total = hit + miss
    ratio = hit / total if total > 0 else 0.0
    lines.append(f"# HELP cache_hit_total 缓存命中次数")
    lines.append(f"# TYPE cache_hit_total counter")
    lines.append(f"cache_hit_total {hit} {now_ms}")
    lines.append(f"cache_miss_total {miss} {now_ms}")
    lines.append(f"# HELP cache_hit_ratio 缓存命中率")
    lines.append(f"# TYPE cache_hit_ratio gauge")
    lines.append(f"cache_hit_ratio {ratio:.4f} {now_ms}")

    # LLM errors
    lines.append(f"# HELP llm_call_errors_total LLM调用失败次数")
    lines.append(f"# TYPE llm_call_errors_total counter")
    for model, count in _metrics_store["llm_call_errors_total"].items():
        lines.append(f'llm_call_errors_total{{model="{model}"}} {count} {now_ms}')

    lines.extend(prometheus_lines(now_ms))
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
