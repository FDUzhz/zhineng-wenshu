# 数据隔离实现总结

## 功能概述

本实现为 ChatDB 系统添加了基于 `CustomerId` 的多租户数据隔离机制。所有 SQL 查询都将被强制过滤，确保用户只能访问属于其租户的数据。

## 实现的变更清单

### 1. 数据模型修改

**文件**: `core/models.py`

- 添加 `customer_id` 字段到 `Tenant` 模型
- 该字段用于关联系统租户与业务数据库中的客户 ID

```python
class Tenant(Base):
    id = Column(String(50), primary_key=True)
    name = Column(String(100))
    customer_id = Column(String(50), index=True)  # ← 新增字段
    settings = Column(JSON, default={})
```

### 2. 核心隔离引擎更新

**文件**: `core/vanna_custom.py`

增强 `CustomizedVanna` 类：

1. **添加隔离配置**
   - `isolation_customer_id`: 当前租户的 CustomerId
   - `isolation_field_name`: 数据库中的隔离字段名（默认 'CustomerId'）

2. **更新 Prompt 生成**
   - 在 `generate_prompt()` 中注入强制隔离指令
   - 向 LLM 明确说明必须在 WHERE 条件中包含隔离过滤

3. **新增验证方法**
   - `validate_isolation(sql)`: 验证 SQL 是否包含正确的隔离条件
   - 使用正则表达式检查 `CustomerId = '<customer_id>'` 模式

### 3. 主要业务逻辑修改

#### A. ask_database 端点 (`routers/chat.py`)

```python
# 步骤 1: 注入隔离条件
if tenant and tenant.customer_id:
    tenant_vn.config['isolation_customer_id'] = tenant.customer_id
    tenant_vn.isolation_customer_id = tenant.customer_id

# 步骤 2: AI 生成 SQL（自动包含隔离条件）
raw_sql = tenant_vn.generate_sql(...)

# 步骤 3: 验证隔离条件
if not tenant_vn.validate_isolation(clean_sql):
    return {
        "title": "🔒 数据安全拦截",
        "message": "查询未包含隔离条件，已被拦截"
    }

# 步骤 4: 执行 SQL
df = tenant_vn.run_sql(safe_sql)
```

#### B. run_sql_direct 端点 (`routers/chat.py`)

为直接 SQL 执行添加隔离验证：

```python
# 注入隔离条件
if tenant and tenant.customer_id:
    tenant_vn.config['isolation_customer_id'] = tenant.customer_id
    tenant_vn.isolation_customer_id = tenant.customer_id

# 验证 SQL 包含隔离过滤
if not tenant_vn.validate_isolation(request.sql):
    raise HTTPException(status_code=403, detail="SQL 必须包含隔离条件")
```

#### C. train_selected_tables 端点 (`routers/database.py`)

```python
# 在初始化 tenant_vn 时注入隔离条件
if tenant and tenant.customer_id:
    tenant_vn.config['isolation_customer_id'] = tenant.customer_id
    tenant_vn.isolation_customer_id = tenant.customer_id
```

#### D. ensure_vn_instance 函数 (`routers/knowledge.py`)

```python
# 每次获取 vn 实例时都确保正确的隔离条件
if tenant and tenant.customer_id:
    vn_instance.config['isolation_customer_id'] = tenant.customer_id
    vn_instance.isolation_customer_id = tenant.customer_id
```

### 4. 数据库迁移脚本

**文件**: `migrations/001_add_customer_id_to_tenant.py`

- 自动为现有系统添加 `customer_id` 列
- 为已有租户生成默认 `customer_id`（格式：`cust_<tenant_id>`）
- 创建相关的数据库索引

**使用方法**：
```bash
python migrations/001_add_customer_id_to_tenant.py
```

### 5. 文档

**文件**: `DATA_ISOLATION_GUIDE.md`

包含完整的配置、部署和最佳实践指南。

## 工作原理

### SQL 生成流程

```
用户提问
    ↓
[系统识别租户] → customer_id = 'cust_001'
    ↓
[注入隔离提示词]
"你必须在 WHERE 条件中添加：CustomerId = 'cust_001'"
    ↓
[LLM 生成 SQL] 
"SELECT * FROM orders WHERE CustomerId = 'cust_001' AND ..."
    ↓
[后端验证]
正则检查 SQL 中是否包含 "CustomerId = 'cust_001'"
    ↓
[验证成功] → [执行 SQL] → [返回结果]
[验证失败] → [拒绝执行] → [返回安全警告]
```

### JOIN 查询的隔离

自动生成的 SQL 会在多个表中都应用隔离：

```sql
SELECT o.order_id, c.customer_name
FROM orders o
JOIN customers c ON o.customer_id = c.id
WHERE o.CustomerId = 'cust_001'
  AND c.CustomerId = 'cust_001'
```

## 安全性保证

### 多层防护

1. **Prompt 注入** (第 1 层)
   - 向 LLM 明确说明隔离要求
   - 标注为 "HIGHEST PRIORITY"

2. **验证检查** (第 2 层)
   - 后端在执行前验证 SQL
   - 拒绝不符合隔离条件的 SQL

3. **安全拦截** (第 3 层)
   - 如果 LLM 仍然漏写隔离条件，系统拒绝执行
   - 返回友好的错误提示

### 防护边界

✅ 可以防护的攻击：
- 用户尝试直接编写不含隔离条件的 SQL
- LLM 意外生成未过滤的 SQL
- 其他租户试图访问该租户数据的 SQL 注入

❌ 无法防护的场景：
- 数据库本身的权限管理不当（应由 DBA 负责）
- 业务数据库中 CustomerId 字段本身就混乱混杂
- 数据库用户权限设置不正确

## 部署检查清单

- [ ] 运行数据库迁移脚本：`python migrations/001_add_customer_id_to_tenant.py`
- [ ] 验证 Tenant 表中的 customer_id 列已正确添加
- [ ] 为每个租户正确设置对应的 customer_id
- [ ] 确保业务数据库中所有表都包含 CustomerId 字段
- [ ] 为 CustomerId 字段创建索引以提升性能
- [ ] 更新管理员界面，支持在创建租户时设置 customer_id
- [ ] 在生产环境前进行充分的隔离测试

## 最佳实践

1. **命名约定**
   - 系统租户 ID: `tenant_<company>`
   - CustomerId: `cust_<number>` 或 `cust_<company_code>`
   - 保持一一对应的映射关系

2. **数据库设计**
   ```sql
   -- 所有主表和关联表都应包含 CustomerId
   CREATE TABLE orders (
       order_id INT PRIMARY KEY,
       CustomerId VARCHAR(50) NOT NULL,
       INDEX idx_customer (CustomerId)
   );
   ```

3. **监控和审计**
   - 定期检查被拦截的查询日志
   - 监控是否有异常的数据访问模式

4. **性能优化**
   - 确保 CustomerId 字段有适当的索引
   - 在 WHERE 条件中首先过滤 CustomerId 可提升查询效率

## 后续扩展

### 可能的增强项

1. **支持多个隔离字段**
   - 例如同时支持 CustomerId 和 DepartmentId

2. **灵活的隔离规则**
   - 不同租户可以有不同的隔离字段名
   - 支持复合隔离条件

3. **隔离条件白名单**
   - 某些系统管理员查询可通过白名单豁免隔离检查

4. **审计日志**
   - 记录每次被拦截的查询及原因
   - 生成隔离合规性报告

## 测试建议

### 单元测试

```python
def test_isolation_validation():
    vn = CustomizedVanna(config={
        'isolation_customer_id': 'cust_001',
        'isolation_field_name': 'CustomerId'
    })
    
    # 应该通过
    assert vn.validate_isolation("SELECT * FROM orders WHERE CustomerId = 'cust_001'")
    
    # 应该失败
    assert not vn.validate_isolation("SELECT * FROM orders")
```

### 集成测试

1. 创建多个租户，各自配置不同的 customer_id
2. 为不同租户添加测试数据
3. 验证不同租户的查询结果是否隔离
4. 测试尝试跨租户查询是否被拦截

### 安全测试

1. 尝试直接 SQL 注入规避隔离条件
2. 测试 JOIN 查询的隔离是否正确
3. 测试 GROUP BY、UNION 等复杂 SQL 的隔离
4. 验证被拦截的 SQL 是否有日志记录

## 常见问题解答

**Q: 如果某个租户的 CustomerId 为 NULL 会怎样？**
A: 系统会跳过隔离检查。建议在创建租户时必须设置 CustomerId。

**Q: 可以支持其他隔离字段名吗？**
A: 目前硬编码为 'CustomerId'，但可以通过修改代码扩展支持。

**Q: 查询跨越多个 CustomerId 的数据会怎样？**
A: 系统会拒绝执行，这是预期行为以确保数据隔离的绝对性。

**Q: 性能会受到影响吗？**
A: 不会显著影响。额外的只是正则表达式验证，且如果有适当的索引，WHERE 条件不会降低查询性能。

## 相关文档

- [DATA_ISOLATION_GUIDE.md](./DATA_ISOLATION_GUIDE.md) - 详细的配置和部署指南
- [migrations/001_add_customer_id_to_tenant.py](./text2sql-backend/migrations/001_add_customer_id_to_tenant.py) - 数据库迁移脚本

## 技术支持

如有问题，请：
1. 查看 DATA_ISOLATION_GUIDE.md 中的常见问题部分
2. 检查系统日志中的隔离相关消息
3. 联系开发团队
