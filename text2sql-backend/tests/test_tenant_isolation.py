from types import SimpleNamespace

from core.tenant_isolation import resolve_tenant_customer_id


def test_tenant_isolation_uses_configured_business_customer_id():
    tenant = SimpleNamespace(id="42", customer_id="cust_9001")

    assert resolve_tenant_customer_id(tenant) == "9001"


def test_tenant_isolation_falls_back_to_tenant_id_for_legacy_tenant():
    tenant = SimpleNamespace(id="42", customer_id=None)

    assert resolve_tenant_customer_id(tenant) == "42"
