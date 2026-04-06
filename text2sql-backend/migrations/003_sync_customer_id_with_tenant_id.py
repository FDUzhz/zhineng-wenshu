"""
数据库迁移脚本：将 tenants.customer_id 与 tenants.id 强制对齐

执行方式：
    python migrations/003_sync_customer_id_with_tenant_id.py

用途：
1. 修复历史数据中 customer_id 与 tenant_id 不一致导致的跨租户查询风险
2. 确保 SaaS 平台隔离标识与业务库 CustomerId 严格一致
"""

import os
import sys

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.db import SessionLocal
from core.models import Tenant


def migrate():
    print("[迁移] 开始同步 customer_id 与 tenant_id ...")
    db = SessionLocal()
    try:
        tenants = db.query(Tenant).all()
        changed = 0

        for tenant in tenants:
            expected = str(tenant.id) if tenant.id is not None else None
            current = str(tenant.customer_id) if tenant.customer_id is not None else None
            if current != expected:
                print(f"[修正] tenant={tenant.id} customer_id: {current} -> {expected}")
                tenant.customer_id = expected
                changed += 1

        db.commit()
        print(f"[完成] 共修正 {changed} 条租户记录。")
    except Exception as e:
        db.rollback()
        print(f"[失败] 迁移失败: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    migrate()
