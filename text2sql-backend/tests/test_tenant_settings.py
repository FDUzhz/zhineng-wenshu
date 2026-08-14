from core.config import get_effective_tenant_settings


def test_legacy_tenant_settings_inherit_current_analysis_defaults():
    settings = get_effective_tenant_settings({"temperature": 0.7})

    assert settings["temperature"] == 0.7
    assert settings["analysis_run_enabled"] is True
    assert settings["analysis_auto_report_enabled"] is True
    assert settings["analysis_llm_sql_review_enabled"] is False


def test_explicit_tenant_feature_override_wins():
    settings = get_effective_tenant_settings({"analysis_run_enabled": False})

    assert settings["analysis_run_enabled"] is False
