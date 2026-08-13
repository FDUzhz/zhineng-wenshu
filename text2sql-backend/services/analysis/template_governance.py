"""Framework-independent governance for immutable analysis template versions."""

from __future__ import annotations

import datetime

from sqlalchemy.orm import Session

from core.models import AnalysisTemplate, AnalysisTemplateVersion, InsightReport


class TemplateGovernanceError(ValueError):
    pass


def list_template_versions(db: Session, template_id: str) -> list[AnalysisTemplateVersion]:
    return db.query(AnalysisTemplateVersion).filter(
        AnalysisTemplateVersion.template_id == template_id,
    ).order_by(AnalysisTemplateVersion.version.desc()).all()


def publish_template_version(db: Session, template: AnalysisTemplate, version_number: int) -> AnalysisTemplateVersion:
    version = db.query(AnalysisTemplateVersion).filter(
        AnalysisTemplateVersion.template_id == template.id,
        AnalysisTemplateVersion.version == version_number,
    ).first()
    if not version:
        raise TemplateGovernanceError("模板版本不存在")
    report = db.query(InsightReport).filter(InsightReport.run_id == template.source_run_id).order_by(
        InsightReport.version.desc()
    ).first()
    if not report:
        raise TemplateGovernanceError("发布前需要先生成可核验的 Agent 综合报告")
    verification = report.verification or {}
    if verification.get("uncited_numeric_claim_count", 0) > 0:
        raise TemplateGovernanceError("报告仍有未引用数据来源的数字结论，核验后才能发布")
    if verification.get("unverified_numeric_claim_count", 0) > 0:
        raise TemplateGovernanceError("报告仍有无法通过结果字段或聚合复算的数字结论，核验后才能发布")
    template.current_version = version.version
    template.status = "published"
    template.scope = "tenant"
    template.updated_at = datetime.datetime.utcnow()
    return version


def archive_template(template: AnalysisTemplate) -> None:
    template.status = "archived"
    template.updated_at = datetime.datetime.utcnow()
