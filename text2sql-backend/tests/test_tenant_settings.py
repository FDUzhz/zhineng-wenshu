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


def test_platform_llm_pool_is_inherited_when_tenant_override_is_empty():
    settings = get_effective_tenant_settings(
        {
            "saved_llms": [],
            "default_llm_id": "",
            "planner_llm_id": "",
            "preview_semantic_llm_id": "",
        },
        {
            "saved_llms": [{"id": "platform_llm", "model": "gpt-4o-mini"}],
            "default_llm_id": "platform_llm",
            "planner_llm_id": "platform_llm",
            "preview_semantic_llm_id": "platform_llm",
        },
    )

    assert settings["saved_llms"] == [{"id": "platform_llm", "model": "gpt-4o-mini"}]
    assert settings["default_llm_id"] == "platform_llm"
    assert settings["planner_llm_id"] == "platform_llm"
    assert settings["preview_semantic_llm_id"] == "platform_llm"
