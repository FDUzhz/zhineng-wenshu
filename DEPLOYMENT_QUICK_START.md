# 数据隔离功能 - 快速部署指南

## 概述

该实现为 ChatDB 系统添加了租户级别的数据隔离机制，所有 SQL 查询都将自动过滤 `CustomerId` 字段，确保用户数据的安全隔离。

## 🚀 快速开始 (3 步)

### 第 1 步: 运行数据库迁移

```bash
cd text2sql-backend
python migrations/001_add_customer_id_to_tenant.py
```

**这一步会**：
- 为 `tenants` 表添加 `customer_id` 列
- 为现有租户自动生成 `customer_id`（格式：`cust_<tenant_id>`）
- 创建相关的数据库索引

### 第 2 步: 验证 CustomerId 字段

确保业务数据库中所有相关表都包含 `CustomerId` 字段：

```sql
-- MySQL 示例
ALTER TABLE orders ADD COLUMN CustomerId VARCHAR(50) AFTER id;
ALTER TABLE customers ADD COLUMN CustomerId VARCHAR(50) AFTER id;

-- 添加索引
ALTER TABLE orders ADD INDEX idx_customer (CustomerId);
ALTER TABLE customers ADD INDEX idx_customer (CustomerId);

-- 更新数据（示例）
UPDATE orders SET CustomerId = 'cust_001' WHERE tenant_id = 1;
UPDATE customers SET CustomerId = 'cust_001' WHERE tenant_id = 1;
```

### 第 3 步: 重启后端服务

```bash
# 如果使用 uvicorn
uvicorn main:app --reload

# 或使用生产环境的启动方式
```

## ✅ 验证部署

### 1. 检查数据库迁移是否成功

```sql
-- 查看 Tenant 表结构
DESC tenants;
-- 或 
DESCRIBE tenants;

-- 应该看到 customer_id 列
```

### 2. 验证隔离是否生效

使用 API 进行测试：

```bash
# 登录获取 token
curl -X POST http://localhost:8000/api/login \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "password"}'

# 获取 token 后，尝试提问
curl -X POST http://localhost:8000/api/ask \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "最近一周的销售额是多少？",
    "history": []
  }'

# 查看返回的 SQL 中是否包含 CustomerId 过滤
```

### 3. 测试隔离安全检查

```bash
# 尝试执行缺少隔离条件的 SQL
curl -X POST http://localhost:8000/api/run_sql \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "sql": "SELECT * FROM orders"
  }'

# 应该收到 403 错误：
# "❌ 安全拦截：您的 SQL 必须包含数据隔离条件 CustomerId = 'cust_001'"
```

## 📋 配置要点

| 项目 | 说明 | 示例 |
|------|------|------|
| tenant_id | 系统中的租户ID | `tenant_netease` |
| customer_id | 业务数据库中的客户ID | `cust_001` |
| CustomerId | 数据库字段名 | 所有表中的列 |

## 🔒 隔离原理

```
用户查询
  ↓
系统识别租户 (tenant_id → customer_id)
  ↓
LLM 生成的 SQL 自动包含: WHERE CustomerId = '<customer_id>'
  ↓
后端验证 SQL 包含隔离条件
  ↓
如果验证通过 → 执行 SQL
如果验证失败 → 拒绝 + 返回错误
```

## 📊 性能影响

- **CPU**: 极小（仅正则表达式验证）
- **内存**: 无额外占用
- **SQL 执行**: 如有正确的索引，无性能影响

**建议**: 为 `CustomerId` 字段创建索引以优化查询性能。

## 🎯 常见场景

### 场景 1: 新用户提问

```
用户: "我们上个月的订单总数是多少？"
  ↓
系统识别: 租户 = tenant_netease, customer_id = cust_001
  ↓
LLM 生成: 
SELECT COUNT(*) as order_count 
FROM orders 
WHERE CustomerId = 'cust_001' 
AND MONTH(order_date) = MONTH(DATE_SUB(NOW(), INTERVAL 1 MONTH))
  ↓
后端验证: ✅ SQL 包含 CustomerId = 'cust_001'
  ↓
执行 SQL 并返回结果
```

### 场景 2: 尝试跨租户查询

```
用户: "对比所有租户的销售额"
  ↓
系统识别: 租户 = tenant_netease, customer_id = cust_001
  ↓
LLM 生成:
SELECT customer_id, SUM(amount) 
FROM orders 
WHERE CustomerId = 'cust_001'  ← 仍然被限制
GROUP BY customer_id
  ↓
后端验证: ✅ SQL 包含隔离条件
  ↓
执行 SQL，但结果只包含 cust_001 的数据
```

### 场景 3: 管理员直接执行 SQL

```
POST /api/run_sql
{
  "sql": "SELECT * FROM customers"
}
  ↓
后端检查: ❌ SQL 缺少 CustomerId 过滤
  ↓
返回 403 错误:
"SQL 必须包含数据隔离条件 CustomerId = 'cust_001'"
```

## 🛠️ 故障排除

### 问题 1: 迁移脚本失败

```
错误: "ALTER TABLE failed"
```

**解决**:
```sql
-- 直接手动添加列（如果自动化失败）
ALTER TABLE tenants ADD COLUMN customer_id VARCHAR(50);
ALTER TABLE tenants ADD INDEX idx_tenants_customer_id (customer_id);
```

### 问题 2: 所有查询都被拦截

```
错误: "SQL 必须包含 CustomerId 过滤"
```

**检查清单**:
1. 确认 Tenant 表中的 customer_id 是否为空
2. 确认业务数据库是否包含 CustomerId 字段
3. 检查日志中的详细错误信息

### 问题 3: 隔离条件不生效

如果发现查询没有被过滤：

```python
# 在 chat.py 中添加调试日志
print(f"[DEBUG] tenant.customer_id = {tenant.customer_id}")
print(f"[DEBUG] Generated SQL = {clean_sql}")
print(f"[DEBUG] Isolation validation = {tenant_vn.validate_isolation(clean_sql)}")
```

## 📚 相关文档

- **详细配置指南**: [DATA_ISOLATION_GUIDE.md](./DATA_ISOLATION_GUIDE.md)
- **实现技术细节**: [IMPLEMENTATION_SUMMARY.md](./IMPLEMENTATION_SUMMARY.md)
- **数据库迁移脚本**: [migrations/001_add_customer_id_to_tenant.py](./text2sql-backend/migrations/001_add_customer_id_to_tenant.py)

## 🔄 更新现有租户的 customer_id

如果需要修改已有租户的 customer_id：

```python
from core.db import SessionLocal
from core.models import Tenant

db = SessionLocal()
tenant = db.query(Tenant).filter(Tenant.id == "tenant_netease").first()
if tenant:
    tenant.customer_id = "new_customer_id"
    db.commit()
    print(f"已更新 {tenant.id} 的 customer_id 为 {tenant.customer_id}")
```

## 🚨 安全提示

1. **不要禁用隔离检查**: 生产环境中必须启用验证
2. **保持 CustomerId 同步**: 系统租户 ID 和业务数据库 CustomerId 应保持一致
3. **定期审计**: 检查日志中的拦截记录
4. **备份数据**: 迁移前备份数据库

## 📞 支持

如有问题，请：

1. 查看 [DATA_ISOLATION_GUIDE.md](./DATA_ISOLATION_GUIDE.md) 中的 FAQ
2. 检查系统日志中的隔离相关信息
3. 联系开发团队

---

**最后更新**: 2026年4月6日
**版本**: 1.0
