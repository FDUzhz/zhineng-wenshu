"""Create durable analysis run tables without changing legacy message data."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.db import engine
from core.models import (
    AnalysisEvent, AnalysisRun, AnalysisSource, AnalysisStep,
    AnalysisTemplate, AnalysisTemplateVersion, InsightReport, ResultArtifact,
)
from services.analysis.schema_maintenance import ensure_analysis_runtime_schema


def migrate():
    tables = [
        AnalysisRun, AnalysisSource, AnalysisStep, ResultArtifact, AnalysisEvent,
        InsightReport, AnalysisTemplate, AnalysisTemplateVersion,
    ]
    for model in tables:
        model.__table__.create(bind=engine, checkfirst=True)
        print(f"[迁移] 已确认表 {model.__tablename__}")
    for column_name in ensure_analysis_runtime_schema(engine):
        print(f"[迁移] 已增加 {column_name}")
    print("[完成] 分析运行表及索引已就绪。")


if __name__ == "__main__":
    migrate()
