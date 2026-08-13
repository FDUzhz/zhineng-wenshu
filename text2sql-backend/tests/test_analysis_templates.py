from core.config import get_default_tenant_settings
from core.models import (
    AnalysisTemplate, AnalysisTemplateVersion, InsightReport, Tenant, User,
)
from repositories.analysis import create_run, new_id
from services.analysis.template_governance import (
    archive_template,
    list_template_versions,
    publish_template_version,
)


def _template_fixture(db):
    db.add(Tenant(id="tenant_templates", customer_id="tenant_templates", settings=get_default_tenant_settings()))
    db.add(User(username="admin_tpl", tenant_id="tenant_templates", password_hash="x", role="admin"))
    db.add(User(username="viewer_tpl", tenant_id="tenant_templates", password_hash="x", role="user"))
    run = create_run(
        db, tenant_id="tenant_templates", username="admin_tpl", session_id="s", db_name="db",
        question="q", trigger_mode="auto", policy_snapshot={}, context_snapshot={},
    )
    template = AnalysisTemplate(
        id="tpl_test", tenant_id="tenant_templates", owner_username="admin_tpl",
        name="销售分析", scope="personal", status="draft", source_run_id=run.id, current_version=1,
    )
    version1 = AnalysisTemplateVersion(
        id="tplv_1", template_id=template.id, version=1,
        definition={"steps": []}, parameter_schema={"type": "object"},
        verification={"artifact_grounded": True}, created_by="admin_tpl",
    )
    version2 = AnalysisTemplateVersion(
        id="tplv_2", template_id=template.id, version=2,
        definition={"steps": [{"title": "区域"}]}, parameter_schema={"type": "object"},
        verification={"artifact_grounded": True}, created_by="admin_tpl",
    )
    report = InsightReport(
        id=new_id("report"), run_id=run.id, version=1, status="completed",
        verification={"uncited_numeric_claim_count": 0, "unverified_numeric_claim_count": 0},
    )
    db.add_all([template, version1, version2, report])
    db.commit()
    return template


def test_template_versions_can_be_reviewed_published_and_archived(test_db):
    template = _template_fixture(test_db)
    versions = list_template_versions(test_db, template.id)
    assert [item.version for item in versions] == [2, 1]

    published_version = publish_template_version(test_db, template, 2)
    test_db.commit()
    assert published_version.version == 2
    assert template.status == "published"
    assert template.scope == "tenant"
    assert template.current_version == 2

    archive_template(template)
    test_db.commit()
    assert template.status == "archived"
