from sqlalchemy.orm import Session

from core.config import get_default_tenant_settings
from core.logging import get_logger
from core.models import Tenant
from core.state import app_state

logger = get_logger()

MIGRATED_SOURCE_IDS_KEY = "business_kb_migrated_source_ids"


def get_migrated_source_ids(settings: dict | None) -> set[str]:
    raw_ids = (settings or {}).get(MIGRATED_SOURCE_IDS_KEY) or []
    return {str(source_id) for source_id in raw_ids if str(source_id).strip()}


def mark_source_migrated(db: Session, tenant: Tenant, source_id: str) -> None:
    if not source_id:
        return
    settings = dict(tenant.settings or get_default_tenant_settings())
    migrated_ids = get_migrated_source_ids(settings)
    if source_id in migrated_ids:
        return
    migrated_ids.add(source_id)
    settings[MIGRATED_SOURCE_IDS_KEY] = sorted(migrated_ids)
    tenant.settings = settings
    db.commit()


def migrate_source_documentation_once(
    db: Session,
    tenant: Tenant,
    tenant_id: str,
    source_id: str,
    source_vn,
) -> int:
    """Move legacy documentation for a source once and persist the watermark."""
    if not source_id:
        return 0

    settings = dict(tenant.settings or get_default_tenant_settings())
    if source_id in get_migrated_source_ids(settings):
        return 0

    moved = app_state.migrate_documentation_to_business_kb(tenant_id, source_vn)
    mark_source_migrated(db, tenant, source_id)
    logger.info(
        "数据源业务文档迁移检查完成",
        tenant_id=tenant_id,
        source_id=source_id,
        moved_count=moved,
    )
    return moved
