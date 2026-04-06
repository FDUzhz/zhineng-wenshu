"""
数据库迁移脚本：为 Tenant 表添加 customer_id 字段以支持数据隔离

执行方式：
    python migrations/001_add_customer_id_to_tenant.py

该脚本会：
1. 如果表中不存在 customer_id 列，则添加它
2. 为现存的租户生成默认的 customer_id（不再添加 cust_ 前缀）
3. 创建必要的索引以优化查询性能
"""
import os
import sys

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect, text
from core.db import engine, SessionLocal
from core.models import Tenant, Base

def migrate():
    """执行迁移"""
    
    print("【数据库迁移】开始检查 Tenant 表结构...")
    
    # 检查表是否存在
    inspector = inspect(engine)
    if 'tenants' not in inspector.get_table_names():
        print("❌ tenants 表不存在，正在创建...")
        Base.metadata.create_all(engine)
        print("✅ tenants 表已创建")
        return
    
    # 检查 customer_id 列是否存在
    columns = inspector.get_columns('tenants')
    column_names = [col['name'] for col in columns]
    
    if 'customer_id' in column_names:
        print("✅ customer_id 列已存在，无需迁移")
        return
    
    print("⚠️ customer_id 列不存在，正在添加...")
    
    # 连接数据库并执行迁移
    db = SessionLocal()
    try:
        # 添加 customer_id 列
        with engine.connect() as connection:
            # 获取数据库类型
            dialect = engine.dialect.name
            
            if dialect == 'sqlite':
                # SQLite 的 ALTER TABLE 语法
                connection.execute(text("""
                    ALTER TABLE tenants 
                    ADD COLUMN customer_id VARCHAR(50)
                """))
                # 创建索引
                connection.execute(text("""
                    CREATE INDEX IF NOT EXISTS idx_tenants_customer_id 
                    ON tenants(customer_id)
                """))
            elif dialect == 'mysql':
                # MySQL 的 ALTER TABLE 语法
                connection.execute(text("""
                    ALTER TABLE tenants 
                    ADD COLUMN customer_id VARCHAR(50) DEFAULT NULL,
                    ADD INDEX idx_tenants_customer_id (customer_id)
                """))
            elif dialect == 'postgresql':
                # PostgreSQL 的 ALTER TABLE 语法
                connection.execute(text("""
                    ALTER TABLE tenants 
                    ADD COLUMN customer_id VARCHAR(50)
                """))
                connection.execute(text("""
                    CREATE INDEX IF NOT EXISTS idx_tenants_customer_id 
                    ON tenants(customer_id)
                """))
            
            connection.commit()
        
        print("✅ customer_id 列已添加")
        
        # 为现存租户生成默认的 customer_id
        tenants = db.query(Tenant).filter(Tenant.customer_id == None).all()
        
        if tenants:
            print(f"🔧 正在为 {len(tenants)} 个租户生成默认 customer_id...")
            for tenant in tenants:
                # 默认直接使用租户标识，不再增加 cust_ 前缀
                tenant.customer_id = str(tenant.id)
                print(f"  - {tenant.id} -> {tenant.customer_id}")
            
            db.commit()
            print(f"✅ 已为 {len(tenants)} 个租户分配 customer_id")
        else:
            print("✅ 所有租户都已有 customer_id")
        
    except Exception as e:
        db.rollback()
        print(f"❌ 迁移失败: {str(e)}")
        raise
    finally:
        db.close()
    
    print("\n【迁移完成】数据库结构已更新！")
    print("\n📝 重要提示：")
    print("1. 请确保所有新创建的租户都设置正确的 customer_id")
    print("2. customer_id 应该与业务数据库中的 CustomerId 值相对应")
    print("3. 后续的所有数据查询都将基于 CustomerId 进行隔离")

if __name__ == "__main__":
    migrate()
