"""Helpers for mapping an application tenant to business-data isolation."""

from __future__ import annotations


def normalize_customer_id(customer_id: str | int | None) -> str | None:
    """Normalize legacy ``cust_``-prefixed business CustomerIds."""
    if customer_id is None:
        return None
    raw = str(customer_id).strip()
    if not raw:
        return None
    if raw.lower().startswith("cust_") and len(raw) > 5:
        return raw[5:]
    return raw


def resolve_tenant_customer_id(tenant) -> str | None:
    """Return the business CustomerId used to isolate a tenant's data.

    ``Tenant.id`` is an application identifier and need not equal the value in
    the connected business database. Older tenants may not have populated
    ``customer_id`` yet, so retain the tenant-id fallback for compatibility.
    """
    if tenant is None:
        return None
    return normalize_customer_id(
        getattr(tenant, "customer_id", None) or getattr(tenant, "id", None)
    )
