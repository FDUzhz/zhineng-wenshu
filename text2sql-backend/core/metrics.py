"""
应用指标与健康检查端点。
"""
import time
from fastapi import APIRouter, Depends

from core.db import SessionLocal
from core.state import app_state

router = APIRouter()

# Prometheus 风格的指标存储（简化版，不引入 prometheus_client 依赖）
_metrics_store: dict[str, list] = {
    "sql_generation_duration_seconds": [],
    "sql_generation_rounds_total": {},
    "cache_hit_total": 0,
    "cache_miss_total": 0,
    "llm_call_errors_total": {},
}


def record_sql_generation_duration(seconds: float):
    _metrics_store["sql_generation_duration_seconds"].append(seconds)
    # keep last 1000
    if len(_metrics_store["sql_generation_duration_seconds"]) > 1000:
        _metrics_store["sql_generation_duration_seconds"] = _metrics_store["sql_generation_duration_seconds"][-1000:]


def record_sql_generation_rounds(rounds: int):
    key = str(rounds)
    _metrics_store["sql_generation_rounds_total"][key] = _metrics_store["sql_generation_rounds_total"].get(key, 0) + 1


def record_cache_hit():
    _metrics_store["cache_hit_total"] += 1


def record_cache_miss():
    _metrics_store["cache_miss_total"] += 1


def record_llm_error(model: str):
    _metrics_store["llm_call_errors_total"][model] = _metrics_store["llm_call_errors_total"].get(model, 0) + 1


@router.get("/api/health")
def health_check():
    """深度健康检查：DB + LLM 连通性。"""
    db_ok = False
    try:
        db = SessionLocal()
        db.execute("SELECT 1")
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
    """Prometheus 兼容格式的应用指标。"""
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

    return lines
