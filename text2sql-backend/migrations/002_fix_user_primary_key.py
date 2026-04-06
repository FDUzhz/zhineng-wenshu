"""
数据库迁移脚本：将 User 表主键从 (username) 改为 (tenant_id, username)

执行方式：
    python migrations/002_fix_user_primary_key.py

该脚本会：
1. 创建临时表，保存原有用户数据
2. 删除原 users 表
3. 创建新的 users 表，使用复合主键 (tenant_id, username)
4. 恢复原有数据
5. 删除临时表

这样不同企业就可以拥有相同的用户名。
"""
import os
import sys

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect, text
from core.db import engine, SessionLocal
from core.models import User, ChatSession, Dashboard, Base

def migrate():
    """执行迁移"""
    
    print("【数据库迁移】开始修改 User 表主键...")
    
    # 检查表是否存在
    inspector = inspect(engine)
    if 'users' not in inspector.get_table_names():
        print("✅ users 表不存在或尚未创建，将使用新主键结构")
        return
    
    # 检查主键结构
    pk_columns = inspector.get_pk_constraint('users')
    pk_column_names = pk_columns.get('constrained_columns', [])
    
    if set(pk_column_names) == {'username', 'tenant_id'}:
        print("✅ User 表主键已经是复合主键 (tenant_id, username)，无需迁移")
        return
    
    if set(pk_column_names) == {'username'}:
        print("⚠️ User 表主键仍是单列 (username)，正在升级为复合主键...")
    else:
        print(f"⚠️ User 表主键格式异常: {pk_column_names}，正在修复...")
    
    db = SessionLocal()
    try:
        # 获取数据库方言
        dialect = engine.dialect.name
        
        with engine.connect() as connection:
            # 保存原有用户数据
            print("📋 正在备份用户数据...")
            result = connection.execute(text("""
                SELECT username, tenant_id, password_hash, role 
                FROM users
            """))
            user_data = result.fetchall()
            print(f"✅ 备份了 {len(user_data)} 个用户")
            
            if dialect == 'sqlite':
                # SQLite 的处理方式
                print("🔧 [SQLite] 正在重建用户表...")
                
                # 1. 保存数据到临时表
                connection.execute(text("""
                    CREATE TABLE users_backup AS
                    SELECT username, tenant_id, password_hash, role
                    FROM users
                """))
                
                # 2. 删除原表
                connection.execute(text("DROP TABLE users"))
                
                # 3. 创建新表（新主键结构）
                connection.execute(text("""
                    CREATE TABLE users (
                        username VARCHAR(50) NOT NULL,
                        tenant_id VARCHAR(50) NOT NULL,
                        password_hash VARCHAR(255),
                        role VARCHAR(20) DEFAULT 'user',
                        PRIMARY KEY (username, tenant_id),
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                    )
                """))
                
                # 4. 恢复数据
                connection.execute(text("""
                    INSERT INTO users (username, tenant_id, password_hash, role)
                    SELECT username, tenant_id, password_hash, role
                    FROM users_backup
                """))
                
                # 5. 清理临时表
                connection.execute(text("DROP TABLE users_backup"))
                
                # 6. 删除旧的 ForeignKey（ChatSession 和 Dashboard）
                # SQLite 不支持灵活的 ALTER TABLE，所以我们只是重新创建这些表
                print("🔧 [SQLite] 重建 ChatSession 和 Dashboard 表...")
                
                # 保存 ChatSession 数据
                chat_result = connection.execute(text("""
                    SELECT id, title, db_name, username, tenant_id, messages, updated_at
                    FROM chat_sessions
                """))
                chat_data = chat_result.fetchall()
                
                # 保存 Dashboard 数据
                dash_result = connection.execute(text("""
                    SELECT id, name, db_name, username, tenant_id, items
                    FROM dashboards
                """))
                dash_data = dash_result.fetchall()
                
                # 删除旧表
                connection.execute(text("DROP TABLE IF EXISTS chat_sessions"))
                connection.execute(text("DROP TABLE IF EXISTS dashboards"))
                
                # 创建新表
                connection.execute(text("""
                    CREATE TABLE chat_sessions (
                        id VARCHAR(100) PRIMARY KEY,
                        title VARCHAR(200),
                        db_name VARCHAR(200),
                        username VARCHAR(50),
                        tenant_id VARCHAR(50),
                        messages JSON DEFAULT '[]',
                        updated_at DATETIME,
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                    )
                """))
                
                connection.execute(text("""
                    CREATE TABLE dashboards (
                        id VARCHAR(100) PRIMARY KEY,
                        name VARCHAR(200),
                        db_name VARCHAR(200),
                        username VARCHAR(50),
                        tenant_id VARCHAR(50),
                        items JSON DEFAULT '[]',
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                    )
                """))
                
                # 恢复数据
                for chat in chat_data:
                    connection.execute(text("""
                        INSERT INTO chat_sessions (id, title, db_name, username, tenant_id, messages, updated_at)
                        VALUES (:id, :title, :db_name, :username, :tenant_id, :messages, :updated_at)
                    """), {
                        "id": chat[0], "title": chat[1], "db_name": chat[2],
                        "username": chat[3], "tenant_id": chat[4],
                        "messages": chat[5], "updated_at": chat[6]
                    })
                
                for dash in dash_data:
                    connection.execute(text("""
                        INSERT INTO dashboards (id, name, db_name, username, tenant_id, items)
                        VALUES (:id, :name, :db_name, :username, :tenant_id, :items)
                    """), {
                        "id": dash[0], "name": dash[1], "db_name": dash[2],
                        "username": dash[3], "tenant_id": dash[4], "items": dash[5]
                    })
                
            elif dialect == 'mysql':
                print("🔧 [MySQL] 正在重建用户表...")
                
                # 1. 禁用外键约束
                connection.execute(text("SET FOREIGN_KEY_CHECKS=0"))
                
                # 2. 保存数据到临时表
                connection.execute(text("""
                    CREATE TABLE users_backup AS
                    SELECT username, tenant_id, password_hash, role
                    FROM users
                """))
                
                # 3. 删除原表及其相关引用
                connection.execute(text("DROP TABLE IF EXISTS chat_sessions"))
                connection.execute(text("DROP TABLE IF EXISTS dashboards"))
                connection.execute(text("DROP TABLE users"))
                
                # 4. 创建新 users 表
                connection.execute(text("""
                    CREATE TABLE users (
                        username VARCHAR(50) NOT NULL,
                        tenant_id VARCHAR(50) NOT NULL,
                        password_hash VARCHAR(255),
                        role VARCHAR(20) DEFAULT 'user',
                        PRIMARY KEY (username, tenant_id),
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id),
                        INDEX idx_username (username),
                        INDEX idx_tenant_id (tenant_id)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """))
                
                # 5. 恢复数据
                connection.execute(text("""
                    INSERT INTO users (username, tenant_id, password_hash, role)
                    SELECT username, tenant_id, password_hash, role
                    FROM users_backup
                """))
                
                # 6. 重建 ChatSession 和 Dashboard
                connection.execute(text("""
                    CREATE TABLE chat_sessions (
                        id VARCHAR(100) PRIMARY KEY,
                        title VARCHAR(200),
                        db_name VARCHAR(200),
                        username VARCHAR(50),
                        tenant_id VARCHAR(50),
                        messages JSON DEFAULT NULL,
                        updated_at DATETIME,
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id),
                        INDEX idx_username (username),
                        INDEX idx_tenant_id (tenant_id)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """))
                
                connection.execute(text("""
                    CREATE TABLE dashboards (
                        id VARCHAR(100) PRIMARY KEY,
                        name VARCHAR(200),
                        db_name VARCHAR(200),
                        username VARCHAR(50),
                        tenant_id VARCHAR(50),
                        items JSON DEFAULT NULL,
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id),
                        INDEX idx_username (username),
                        INDEX idx_tenant_id (tenant_id)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """))
                
                # 7. 清理临时表
                connection.execute(text("DROP TABLE users_backup"))
                
                # 8. 重新启用外键约束
                connection.execute(text("SET FOREIGN_KEY_CHECKS=1"))
                
            elif dialect == 'postgresql':
                print("🔧 [PostgreSQL] 正在重建用户表...")
                
                # 保存数据
                connection.execute(text("""
                    CREATE TABLE users_backup AS
                    SELECT username, tenant_id, password_hash, role
                    FROM users
                """))
                
                # 删除相关表
                connection.execute(text("DROP TABLE IF EXISTS chat_sessions CASCADE"))
                connection.execute(text("DROP TABLE IF EXISTS dashboards CASCADE"))
                connection.execute(text("DROP TABLE users CASCADE"))
                
                # 创建新表
                connection.execute(text("""
                    CREATE TABLE users (
                        username VARCHAR(50) NOT NULL,
                        tenant_id VARCHAR(50) NOT NULL,
                        password_hash VARCHAR(255),
                        role VARCHAR(20) DEFAULT 'user',
                        PRIMARY KEY (username, tenant_id),
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                    )
                """))
                
                connection.execute(text("CREATE INDEX idx_users_username ON users(username)"))
                connection.execute(text("CREATE INDEX idx_users_tenant_id ON users(tenant_id)"))
                
                # 恢复数据
                connection.execute(text("""
                    INSERT INTO users (username, tenant_id, password_hash, role)
                    SELECT username, tenant_id, password_hash, role
                    FROM users_backup
                """))
                
                # 重建相关表
                connection.execute(text("""
                    CREATE TABLE chat_sessions (
                        id VARCHAR(100) PRIMARY KEY,
                        title VARCHAR(200),
                        db_name VARCHAR(200),
                        username VARCHAR(50),
                        tenant_id VARCHAR(50),
                        messages JSONB DEFAULT '[]'::jsonb,
                        updated_at TIMESTAMP,
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                    )
                """))
                
                connection.execute(text("CREATE INDEX idx_chat_sessions_username ON chat_sessions(username)"))
                connection.execute(text("CREATE INDEX idx_chat_sessions_tenant_id ON chat_sessions(tenant_id)"))
                
                connection.execute(text("""
                    CREATE TABLE dashboards (
                        id VARCHAR(100) PRIMARY KEY,
                        name VARCHAR(200),
                        db_name VARCHAR(200),
                        username VARCHAR(50),
                        tenant_id VARCHAR(50),
                        items JSONB DEFAULT '[]'::jsonb,
                        FOREIGN KEY (tenant_id) REFERENCES tenants(id)
                    )
                """))
                
                connection.execute(text("CREATE INDEX idx_dashboards_username ON dashboards(username)"))
                connection.execute(text("CREATE INDEX idx_dashboards_tenant_id ON dashboards(tenant_id)"))
                
                # 清理
                connection.execute(text("DROP TABLE users_backup"))
            
            connection.commit()
        
        print("✅ User 表主键已成功升级为复合主键 (username, tenant_id)")
        print("\n📝 重要提示：")
        print("1. 现在不同企业可以拥有相同的用户名")
        print("2. 每个企业内的用户名仍然是唯一的")
        print("3. 登录时系统会根据用户名和密码查找匹配的用户，可能跨越多个企业")
        
    except Exception as e:
        print(f"❌ 迁移失败: {str(e)}")
        raise
    finally:
        db.close()
    
    print("\n【迁移完成】用户表结构已更新！")

if __name__ == "__main__":
    migrate()
