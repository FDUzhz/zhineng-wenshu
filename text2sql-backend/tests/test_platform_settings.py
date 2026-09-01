from core.config import get_platform_settings
from core.models import Tenant


def test_get_platform_settings_reads_system_tenant(test_db):
    test_db.add(Tenant(id="SYSTEM", settings={
        "saved_llms": [{"id": "platform_llm", "model": "gpt-4o-mini"}],
        "default_llm_id": "platform_llm",
    }))
    test_db.commit()

    settings = get_platform_settings(test_db)

    assert settings["default_llm_id"] == "platform_llm"
    assert settings["saved_llms"][0]["id"] == "platform_llm"
