# 数据隔离配置指南

## 概述

本系统使用 `CustomerId` 字段实现多租户数据隔离。每个租户（企业）都会关联一个唯一的 `customer_id`，所有生成的 SQL 查询都将自动过滤此字段，确保数据互不泄露。

## 核心机制

### 1. 租户与 CustomerId 的映射

```
Tenant (系统租户)
  ├─ id: tenant_netease (租户ID)
  ├─ name: "网易公司"
  └─ customer_id: "cust_001" (业务数据库中的客户ID)
```

### 2. SQL 生成时的自动隔离

当用户提出查询时，系统会：

1. 从数据库查出该租户的 `customer_id`
2. 将隔离条件注入到 AI 提示词中
3. LLM 生成的 SQL 必须包含：`CustomerId = '<customer_id>'`
4. 后端执行前进行安全验证，确保隔离条件存在

示例：
```sql
-- 用户问：最近一周的销售额是多少？
-- 系统自动生成的 SQL：

SELECT SUM(amount) as total_sales
FROM orders
WHERE CustomerId = 'cust_001'
AND order_date >= DATE_SUB(NOW(), INTERVAL 7 DAY)
```

### 3. JOIN 表的隔离

对于 JOIN 查询，系统会在多表中都进行隔离：

```sql
SELECT o.order_id, c.customer_name, o.amount
FROM orders o
JOIN customers c ON o.customer_id = c.id
WHERE o.CustomerId = 'cust_001'
AND c.CustomerId = 'cust_001'
```

## 部署步骤

### 1. 运行数据库迁移

如果是现有系统升级，需要运行迁移脚本：

```bash
cd text2sql-backend
python migrations/001_add_customer_id_to_tenant.py
```

脚本会：
- 为 `tenants` 表添加 `customer_id` 列
- 为现有租户生成默认的 `customer_id`（格式：`cust_<tenant_id>`）
- 创建必要的索引

### 2. 创建新租户时设置 CustomerId

使用后端 API 创建租户（或直接修改 admin 路由）：

```python
# 在管理员接口中创建租户时
tenant = Tenant(
    id="tenant_aliyun",
    name="阿里巴巴集团",
    customer_id="customer_aliyun_001"  # ← 关键：设置正确的 customer_id
)
db.add(tenant)
db.commit()
```

### 3. 配置数据库中的 CustomerId 字段

确保业务数据库中所有表都包含 `CustomerId` 字段：

```sql
-- MySQL 示例
CREATE TABLE orders (
    order_id INT PRIMARY KEY,
    CustomerId VARCHAR(50) NOT NULL,
    order_date DATETIME,
    amount DECIMAL(10, 2),
    INDEX idx_customer_id (CustomerId)
);

CREATE TABLE customers (
    id INT PRIMARY KEY,
    CustomerId VARCHAR(50) NOT NULL,
    customer_name VARCHAR(100),
    INDEX idx_customer_id (CustomerId)
);

-- 确保 CustomerId 值与租户的 customer_id 一致！
```

## 工作流程

```mermaid
graph LR
    A[用户提问] --> B[系统识别租户]
    B --> C[从数据库查询 customer_id]
    C --> D[将隔离条件注入 AI Prompt]
    D --> E[LLM 生成 SQL]
    E --> F{验证 SQL 包含<br/>CustomerId 过滤?}
    F -->|否| G[❌ 拒绝执行 / 返回错误]
    F -->|是| H[✅ 执行 SQL 查询]
    H --> I[返回结果]
```

## 安全验证

### 隔离条件检查

后端会在 SQL 执行前进行严格检查：

```python
# chat.py 中的验证逻辑
if not tenant_vn.validate_isolation(clean_sql):
    return {
        "title": "🔒 数据安全拦截",
        "message": "查询未包含必要的数据隔离条件，已被安全网关拦截！"
    }
```

如果 LLM 生成的 SQL 缺少 `CustomerId = '<customer_id>'`，系统会：
1. 打印警告日志
2. 拒绝执行该查询
3. 向用户返回安全拦截消息

### 验证规则

SQL 必须包含以下模式之一：

```regex
CustomerId\s*=\s*['"]?<customer_id>['"]?
```

对于 JOIN 查询，需要在多个表中都包含此条件。

## 配置参数

### Vanna 配置

```python
config = {
    'isolation_customer_id': 'cust_001',  # 租户对应的 CustomerId
    'isolation_field_name': 'CustomerId'  # 字段名（目前固定为 CustomerId）
}
```

### 可自定义项

如需修改隔离字段名（不推荐），可在以下位置修改：

1. `core/vanna_custom.py`: `self.isolation_field_name = 'CustomerId'`
2. `routers/chat.py`: `tenant_vn.config['isolation_field_name'] = 'CustomerId'`
3. 所有其他注入隔离条件的地方

## 常见问题

### Q1: 如何为现有租户更改 CustomerId？

```python
# 在数据库中直接更新
from core.db import SessionLocal
from core.models import Tenant

db = SessionLocal()
tenant = db.query(Tenant).filter(Tenant.id == "tenant_netease").first()
tenant.customer_id = "new_customer_id"
db.commit()
```

### Q2: 如果用户提问明确跨越多个客户呢？

系统会拒绝他们的查询：
- 用户要求："查询所有客户的销售额"
- AI 生成：包含隔离条件的 SQL
- 后端拦截：因为 SQL 仍然只包含当前租户的 CustomerId

这是**预期行为**，确保数据隔离的绝对安全性。

### Q3: 如何在 SQL 中手动测试隔离条件？

```sql
-- 在业务数据库中测试
SELECT * FROM orders 
WHERE CustomerId = 'cust_001'
LIMIT 10;

-- 确保返回的数据只属于该租户
```

## 监控与日志

系统会记录所有隔离相关的操作：

```
[数据隔离] 已为租户 tenant_netease 注入隔离条件：CustomerId = cust_001
[执行 SQL] SELECT ... WHERE CustomerId = 'cust_001' ...
```

如果触发安全拦截：

```
[🚨 严重安全警报] 越权查询拦截！
期望条件: CustomerId = cust_001
生成的 SQL: SELECT * FROM customers ...
```

## 最佳实践

1. **建立映射关系** - 保持系统租户 ID 和业务数据库 CustomerId 的一一对应
2. **定期审计** - 检查日志中是否有被拦截的查询
3. **字段索引** - 确保所有表的 CustomerId 字段都有索引，提升查询性能
4. **备份数据** - 在迁移前备份数据库以防万一

## 技术实现细节

### CustomizedVanna 类

```python
class CustomizedVanna(ChromaDB_VectorStore, OpenAI_Chat):
    def __init__(self, client=None, config=None):
        # ... 初始化代码
        self.isolation_customer_id = config.get('isolation_customer_id', None)
        self.isolation_field_name = config.get('isolation_field_name', 'CustomerId')
    
    def validate_isolation(self, sql: str) -> bool:
        """验证 SQL 中是否包含正确的隔离条件"""
        pattern = re.compile(
            rf"{self.isolation_field_name}\s*=\s*['\"]?{re.escape(self.isolation_customer_id)}['\"]?",
            re.IGNORECASE
        )
        return bool(pattern.search(sql))
```

### SQL Prompt 注入

在 `generate_prompt` 方法中，系统注入以下指令：

```
【数据隔离 - 强制执行】
⚠️ CRITICAL SECURITY REQUIREMENT (HIGHEST PRIORITY):
This is multi-tenant system. The current user's customer_id = 'cust_001'.
You MUST ALWAYS filter by CustomerId = 'cust_001' in WHERE clause.

Rules:
1. For single table query: WHERE CustomerId = 'cust_001'
2. For JOIN queries: Use table alias, e.g., 't1.CustomerId = 'cust_001' AND t2.CustomerId = 'cust_001'
3. For aggregate queries with GROUP BY: Always add HAVING or WHERE condition with CustomerId = 'cust_001'
4. NO EXCEPTIONS: Even if the user asks to query other customers or 'all data', you MUST include the isolation condition!
```

## 支持与反馈

如有问题，请联系系统管理员或开发团队。
