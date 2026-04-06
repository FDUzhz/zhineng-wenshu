# 多租户用户隔离安全分析与修复

## 问题描述

你提出了一个很好的多租户安全问题：**是否会出现用户名相同、密码不同的多个不同企业下的用户？**

答案是：**现有系统存在设计缺陷，无法支持这种场景，但这反而是个安全隐患。**

## 现有系统的问题

### 问题 1: 主键设计不合理

**原有设计**:
```python
class User(Base):
    username = Column(String(50), primary_key=True)  # ← 全局唯一的主键
    tenant_id = Column(String(50), ForeignKey("tenants.id"))
```

**问题**:
- `username` 是全局唯一的主键
- 这意味着整个 SaaS 平台中，用户名必须全局唯一
- **不同企业不能拥有相同的用户名**，这违反了多租户原则

**具体案例**:
```
企业 A (tenant_aliyun)：想创建用户 "admin"
企业 B (tenant_netease)：也想创建用户 "admin"
结果：第二个企业无法创建这个用户名（主键冲突异常）
```

### 问题 2: 登录逻辑不安全

**原有登录逻辑**:
```python
user = db.query(User).filter(User.username == req.username).first()
if not user or user.password_hash != req.password:
    raise HTTPException(status_code=401, detail="用户名或密码错误")
```

**问题**:
1. 即使somehow有多个相同用户名（跨企业），这个查询会随机返回其中一个
2. 没有考虑用户应该属于哪个企业
3. 可能导致用户误登到错误的企业

### 问题 3: 关联表的 ForeignKey 错误

```python
class ChatSession(Base):
    username = Column(String(50), ForeignKey("users.username"))  # ← 错误！
    tenant_id = Column(String(50), ForeignKey("tenants.id"))
```

**问题**:
- `username` 不能单独作为 ForeignKey（因为不是主键）
- 如果企业 A 有用户 "admin"，企业 B 也有用户 "admin"，查询会产生歧义

## 解决方案

### 修改 1: 使用复合主键

**新设计**:
```python
class User(Base):
    __tablename__ = "users"
    # 复合主键：(tenant_id, username)
    username = Column(String(50), primary_key=True)
    tenant_id = Column(String(50), ForeignKey("tenants.id"), primary_key=True)
    password_hash = Column(String(255))
    role = Column(String(20), default="user")
```

**优势**:
- ✅ 同一企业内 username 唯一
- ✅ 不同企业可以拥有相同 username
- ✅ 完全符合多租户原则

**示例**:
```
users 表数据：
┌──────────────┬──────────────┬──────────┐
| username     | tenant_id    | password |
├──────────────┼──────────────┼──────────┤
| admin        | tenant_aliyun| hash_A   |
| admin        | tenant_netease| hash_B  |  ← 不同企业可有相同用户名
| user1        | tenant_aliyun| hash_C   |
| user1        | tenant_netease| hash_D  |
└──────────────┴──────────────┴──────────┘
```

### 修改 2: 更新登录逻辑

**新登录逻辑**:
```python
@router.post("/api/login")
async def system_login(req: LoginRequest, db: Session = Depends(get_db)):
    # 查询所有使用该用户名的用户（可能来自不同企业）
    users = db.query(User).filter(User.username == req.username).all()
    
    if not users:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    
    # 遍历查找密码匹配的用户
    matched_user = None
    for user in users:
        if user.password_hash == req.password:
            matched_user = user
            break
    
    if not matched_user:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    
    # 签发令牌
    token_data = {
        "username": matched_user.username,
        "role": matched_user.role,
        "tenant_id": matched_user.tenant_id  # ← 确保返回正确的企业
    }
    access_token = create_access_token(token_data)
    return {...}
```

**特点**:
- ✅ 从任何企业的用户名开始，逐个检查密码
- ✅ 找到匹配的用户后，返回其企业 ID
- ✅ 用户会被正确地路由到其所属企业

**潜在问题**:
- ⚠️ 如果一个用户在多个企业中都存在且密码相同，会登录到第一个匹配的企业
- ⚠️ 前端可能需要改进以支持用户选择企业

### 修改 3: 修复关联表的 ForeignKey

**ChatSession**:
```python
# 原来（错误）
username = Column(String(50), ForeignKey("users.username"))

# 现在（正确）
username = Column(String(50), index=True)  # 不作为 ForeignKey
# 通过 (tenant_id, username) 组合关联 User
```

**Dashboard**:  
```python
# 同样的修改
username = Column(String(50), index=True)  # 不作为 ForeignKey
```

## 执行迁移

### 步骤 1: 备份数据库
```bash
# 非常重要！
cp text2sql-backend/saas_production.db text2sql-backend/saas_production.db.backup
```

### 步骤 2: 运行迁移脚本
```bash
cd text2sql-backend
python migrations/002_fix_user_primary_key.py
```

**该脚本会**:
1. 保存所有用户数据
2. 重建 users 表（使用复合主键）
3. 重建 chat_sessions 和 dashboards 表
4. 恢复所有数据

### 步骤 3: 重启后端
```bash
# 重启 Flask/FastAPI 服务
uvicorn main:app --reload
```

## 安全性分析

### 防护的场景

✅ **数据隔离**
- 子公司 A 的员工 "alice" 无法看到子公司 B 的 "alice" 的数据
- JWT token 中明确包含 tenant_id，所有查询都会过滤该字段

✅ **防御跨企业越权**
- 即使攻击者知道其他企业的用户名，也无法用错误的密码登录
- 即使somehow登录了，JWT token 中的 tenant_id 会指向错误的企业

✅ **用户名冲突**
- 同一个用户名在多个企业中可以相同
- 系统根据密码来区分用户身份

### 仍需注意的风险

⚠️ **登录歧义**
- 假设用户 "admin" 在企业 A 和企业 B 都存在，且密码相同
- 登录时会返回第一个匹配的企业（A）
- **建议**: 前端改进，让用户在登录前选择企业

⚠️ **时序攻击**
- 如果攻击者知道多个企业的用户名，可能通过登录响应时间差异推断信息
- **建议**: 在所有用户不存在/密码错误的情况下返回相同的错误信息

⚠️ **密码碰撞**
- 如果多个企业的同名用户使用相同密码，登录时会进入第一个企业
- **建议**: 教育用户使用不同密码，或在登录界面明确选择企业

## 测试验证

### 测试场景 1: 创建重复用户名

```bash
# 创建企业 A 的用户 "alice"
POST /api/users
{
  "username": "alice",
  "password": "password123",
  "role": "user"
}
# 返回: 200 OK

# 创建企业 B 的用户 "alice"（需要切换身份到企业 B）
# 之前会失败（主键冲突），现在应该成功
# 返回: 200 OK
```

### 测试场景 2: 登录验证

```bash
# 企业 A 的用户 alice (密码: password123)
POST /api/login
{ "username": "alice", "password": "password123" }
# 返回: tenant_id = "tenant_aliyun"

# 企业 B 的用户 alice (密码: password456)
POST /api/login
{ "username": "alice", "password": "password456" }
# 返回: tenant_id = "tenant_netease"

# 密码错误
POST /api/login
{ "username": "alice", "password": "wrongpassword" }
# 返回: 401 unauthorized
```

### 测试场景 3: 数据隔离

```bash
# 企业 A 的 alice 登录后查询自己的会话
GET /api/chat_sessions (with token from tenant_a)
# 应该只看到属于 tenant_aliyun 的会话

# 企业 B 的 alice 登录后查询自己的会话
GET /api/chat_sessions (with token from tenant_b)
# 应该只看到属于 tenant_netease 的会话
```

## 迁移后检查清单

- [ ] 备份数据库已创建
- [ ] 迁移脚本成功运行，无错误
- [ ] users 表包含复合主键 (username, tenant_id)
- [ ] 所有原有用户数据已恢复
- [ ] chat_sessions 表已重建
- [ ] dashboards 表已重建
- [ ] 后端服务正常启动
- [ ] 可以成功创建不同企业的同名用户
- [ ] 登录功能正常
- [ ] 数据隔离仍然有效

## 前端改进建议

虽然后端已经支持，但前端可以进一步改进用户体验：

### 选项 1: 企业选择 UI
```javascript
// 登录前让用户选择企业
<Form>
  <Form.Item label="企业" name="tenant_id">
    <Select 
      options={[
        { label: "阿里巴巴", value: "tenant_aliyun" },
        { label: "网易", value: "tenant_netease" }
      ]}
    />
  </Form.Item>
  <Form.Item label="用户名" name="username" />
  <Form.Item label="密码" name="password" />
</Form>
```

### 选项 2: 用户名改进
```javascript
// 用户名改成 "company:username" 的格式
// 例如 "tenant_aliyun:alice"，"tenant_netease:alice"
```

## 总结

| 方面 | 修改前 | 修改后 |
|------|--------|--------|
| 主键 | username (全局唯一) | (username, tenant_id) 复合主键 |
| 不同企业同名用户 | ❌ 不支持 | ✅ 支持 |
| 登录逻辑 | 单表查询 | 遍历查询 + 密码验证 |
| 关联表FK | username FK | (tenant_id, username) 组合引用 |
| 多租户隔离 | ⚠️ 不完美 | ✅ 更完善 |

## 参考资源

- 迁移脚本: `migrations/002_fix_user_primary_key.py`
- 修改文件:
  - `core/models.py` - 主键结构
  - `routers/auth.py` - 登录逻辑
