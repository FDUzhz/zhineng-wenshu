# 代码审查与 DDL 缺陷分析报告

> 审查日期：2026-07-01
> 审查范围：git diff 改动 + DDL 文件 + 评估报告交叉分析

---

## 第一部分：代码审查（Git Diff 改动）

审查文件：
- `text2sql-backend/core/settings.py`
- `text2sql-backend/core/vanna_custom.py`
- `text2sql-backend/routers/chat.py`
- `text2sql-backend/routers/database.py`
- `text2sql-backend/services/rag_retriever.py`
- `text2sql-frontend/src/config.js`
- `text2sql-frontend/vite.config.js`

### 🔴 严重 Bug

#### 1. `domain_prompt` 硬编码了特定租户的表名和业务规则

**文件**: `text2sql-backend/routers/chat.py:1838-1845`

```python
domain_prompt = """
【专属业务逻辑防坑指南（极其重要）】
1. 活动参与有效性：只要查询涉及到 `afe_activity_record`，必须强制追加条件...
2. ParticipantId 陷阱：只有当 `afe_activity` 表的 `SuitableTarget = 'Customer'` 时...
3. 首购判定红线：判断首购...必须且只能通过 `fls_firstbuy_member` 表...
4. 积分与余额口径：...去 `mka_integraldetails` 表按 `PointType`...
5. 【复杂嵌套与别名红线】：...
"""
```

**问题**：这段 prompt 之前叫"蜂铃系统专属业务逻辑防坑指南"，改名去掉了"蜂铃系统"字样但内容完全没变。`afe_activity_record`、`afe_activity`、`mka_memberses`、`fls_firstbuy_member`、`mka_integraldetails` 这些表名对**所有租户**都会注入到 prompt 中。如果有租户连接的是完全不同的数据库，LLM 会被这些无关规则误导。

**影响**：多租户场景下，非蜂铃系统的租户会得到错误的 SQL 生成指导，尝试引用不存在的表和字段。

**建议**：将 `domain_prompt` 也改为从向量库中的 documentation 训练数据动态检索获得，或至少从租户配置中按需加载。

---

#### 2. `_supplemental_tables` 过滤条件过于激进，会漏掉合法表名

**文件**: `text2sql-backend/routers/chat.py:1943`

```python
if len(_t) > 4 and "_" in _t:
    _supplemental_tables.add(_t.lower())
```

**问题**：这个过滤条件要求表名长度 > 4 且必须包含下划线。以下合法表名会被**排除**：
- `users`、`orders`、`items`、`logs`、`sales`（无下划线）
- `user`、`item`、`log`、`tag`、`msg`（长度 ≤ 4）

**影响**：如果规则文档中用反引号标注了 `users` 表，但由于缺少下划线被过滤掉，那么这个表不会被补充到 DDL 检索中，导致语义鸿沟问题依然存在。

**建议**：改为更宽松的过滤：
```python
if re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', _t) and len(_t) >= 2:
    _supplemental_tables.add(_t.lower())
```

---

### 🟡 中等问题

#### 3. `filter_similar_sql_items` 在 DDL 为空时不过滤任何 SQL 示例

**文件**: `text2sql-backend/services/rag_retriever.py:372-373`

```python
available_tables = extract_table_names_from_ddl(current_ddl)
if available_tables and sql_tables and not sql_tables.issubset(available_tables):
    continue
```

**问题**：如果 `current_ddl` 为空字符串（DDL 检索完全失败），`available_tables` 为空集合。此时条件 `available_tables and ...` 为 `False`，**所有 SQL 示例都会通过**。

**影响**：当 DDL 检索失败时，可能注入完全不相关的 few-shot SQL 示例。虽然在 `ask_database` 中会在 DDL 为空时提前拦截（RAG 质量闸门），但如果 `filter_similar_sql_items` 被其他路径调用，仍有风险。

**建议**：当 `available_tables` 为空时，至少检查 `_sql_looks_cross_dialect`。

---

#### 4. `get_similar_question_sql` 被调用了两次

**文件**: `text2sql-backend/routers/chat.py:1928-1934, 2160-2167`

第一次在 DDL 检索前（用于提取 supplemental tables），第二次在 DDL 检索后（用于 few-shot 示例）。虽然有缓存，但如果缓存 TTL 极短或有并发问题，两次调用可能返回不同结果。

---

#### 5. PostgreSQL schema 硬编码为 `'public'`

**文件**: `text2sql-backend/routers/database.py:100, 633`

```python
# _fetch_table_comment_map
WHERE n.nspname = 'public' AND c.relname IN (...)
# get_database_tables
WHERE t.table_schema = 'public' AND t.table_type IN (...)
```

**问题**：不支持多 schema 部署的 PostgreSQL 数据库。

---

### 🟢 低风险问题

#### 6. `_build_table_ddl_map` 未知表名兜底逻辑

**文件**: `text2sql-backend/routers/database.py:202-206`

```python
else:
    table_dict[target_t] = []  # 为意外表创建新条目
```

如果 database 对表名做了大小写转换，可能导致最终 DDL 映射 key 不匹配。

#### 7. `db_name` 提取逻辑在多冒号场景下脆弱

**文件**: `text2sql-backend/routers/database.py:87`

```python
db_name = active_db_name.split(":")[-1].strip() if ":" in active_db_name else ""
```

`split(":")[-1]` 在多冒号情况下只取最后一段，实践中极少发生。

#### 8. `DisabledBgeEmbeddingFunction` 错误提示中文硬编码

**文件**: `text2sql-backend/core/vanna_custom.py:43-46`

国际化部署时需要修改。

---

### ✅ 确认安全的改进

以下改动经审查确认无问题：

1. **`_sql_literal` 替代直接 f-string 拼接** — 修复了潜在的 SQL 注入风险
2. **ClickHouse 表注释读取** — 从 `''` 改为 `comment` 列
3. **BGE 模型优雅降级** — 离线环境不会 crash
4. **`_with_temp_env` 环境变量管理** — 正确恢复原始值
5. **表注释规范化 `_normalize_db_comment`** — 正确处理 NaN/None/null
6. **ClickHouse 时间函数 prompt 规范** — 函数名一致正确（`subtractMonths`/`subtractDays`）

---

## 第二部分：DDL 缺陷分析（结合评估报告）

评估报告样本：`test/evaluation_report_quick_clusters.csv`（32 个失败用例）
DDL 来源：`doc/data_asset_schemas_1782876932722.sql`

### 评估结果根因分布

| 根因分类 | 数量 | 占比 |
|---------|------|------|
| AI 用错表 | 14 | 43.8% |
| 输出字段缺失 | 9 | 28.1% |
| RAG 召回缺表 | 8 | 25.0% |
| 基准SQL失败 | 1 | — |

---

### 🔴 严重问题：表级注释缺失或歧义（导致 RAG 无法命中、AI 选错表）

#### 1. 5 张表完全没有 COMMENT

| 表名 | 影响题目 |
|------|---------|
| `lgs_client_instoreorderdetails` | Q-W01, W02, P03 |
| `lgs_clientallocationdetails` | Q-W01, W02, W04, P03 |
| `lgs_clientexitstoreorderdetails` | Q-W01, W02, W06 |
| `lgs_clientoutstoreorderdetails` | Q-W01, W02, W06, W07, W09 |
| `lgs_allocationdetails` | Q-W04 |

**问题**：这些表在 RAG 向量检索阶段完全无法靠语义匹配到。建议补充：

```sql
-- lgs_client_instoreorderdetails  COMMENT '经销商入库明细表（按月份+经销商+产品维度）'
-- lgs_clientallocationdetails     COMMENT '经销商调拨明细表（记录经销商之间产品调拨的收发双方和数量）'
-- lgs_clientexitstoreorderdetails COMMENT '经销商退货/退库明细表（按月份+经销商+产品维度）'
-- lgs_clientoutstoreorderdetails  COMMENT '经销商出库明细表（按月份+经销商+产品维度）'
-- lgs_allocationdetails           COMMENT '仓库调拨明细表（记录仓库之间产品调拨的收发双方和数量）'
```

---

#### 2. `lgs_fakeqrecs` vs `afe_scanqrcode_record` 语义混淆（导致 4+ 题全错）

这是**最严重**的 DDL 语义问题。

| 表 | 当前 COMMENT | 问题 |
|----|-------------|------|
| `lgs_fakeqrecs` | `'防伪码查询记录表'` | 基本清晰 |
| `afe_scanqrcode_record` | `'扫码记录表（关联 afe_activity.ActivityId）'` | **误导性极强** |

**受影响题目**：Q-S02, S03, S04, S06（全部选错表 — 标准答案需 `lgs_fakeqrecs`，AI 选了 `afe_scanqrcode_record`）

**根因分析**：

1. 用户问"防伪码查询"，`afe_scanqrcode_record` 的 `QrcodeType` 枚举值含 `'AntiFake=防伪码'`，还有 `IsFleeing`（窜货），LLM 优先联想该表
2. `lgs_fakeqrecs` 的字段以 `F` 前缀开头（`FantiFakeBar`、`FQryStatus`、`FQryType`），这是 C# 遗留命名，LLM 不熟悉
3. `FQryStatus` 注释 `窜货状态: 1=未窜货, 2=窜货, 3=未知` — 列名叫"查询状态"但注释却说"窜货状态"，自相矛盾
4. 两表都有 `IsFleeing`（窜货），含义重叠但业务边界不清晰

**建议修复**：

- `afe_scanqrcode_record` COMMENT 改为：
  ```
  '营销扫码记录表 — 消费者扫码参与营销活动/积分的记录，非防伪码查询。防伪码查询请使用 lgs_fakeqrecs'
  ```

- `lgs_fakeqrecs.FQryStatus` 注释修正为：
  ```
  '查询状态: 1=首次查询, 2=多次查询, 3=冻结, 4=错误, 6=未激活'
  ```
  （此字段与 `QueryStatus` 存在重复，需确认业务含义后修正）

- `lgs_fakeqrecs.FQryType` 补充枚举值说明

---

#### 3. `bis_store` 与 `mka_memberses.StoreId` 的业务边界不清晰（4 题用错表）

| 题目 | 用户问法 | 标准表 | AI 选的表 |
|------|---------|--------|----------|
| Q-068 | 各经销商名下分别有多少家门店？ | `mka_memberses` | `bis_store` |
| Q-070 | 哪些门店至今没有任何会员注册？ | `afe_scanqrcode_record` + `mka_memberses` | `bis_store` |
| Q-072 | 近90天有/无扫码行为的门店各有多少？ | `afe_scanqrcode_record` + `mka_memberses` | `bis_store` |
| Q-075 | 各经销商下门店新增情况 | `mka_memberses` | `bis_store` |

**根因**：`bis_store` COMMENT `'门店主表'` 太诱人了。LLM 看到任何"门店"相关问题直接选它。但本业务系统中"门店"存在多个维度：

| 表 | 门店含义 | 说明 |
|----|---------|------|
| `bis_store` | 组织架构中的门店注册数据 | 系统行政注册的门店 |
| `mka_memberses.StoreId` | 会员所属门店 | 会员注册时绑定的门店 |
| `afe_scanqrcode_record.StoreId` | 扫码发生门店 | 消费者扫码时的地理位置门店 |

**建议修复**：

- `bis_store` COMMENT 改为：
  ```
  '组织架构门店注册表 — 仅记录行政/系统层面的门店主数据。业务查询中"门店"通常指向发生过业务行为的门店，应优先使用对应业务表的StoreId字段'
  ```

- 在各业务表的门店字段上补充说明其业务含义，例如 `mka_memberses.StoreId` 注释补充 `此字段代表会员注册/绑定的门店，可用于按门店统计会员数`

---

### 🟡 中等问题：列级注释误导或缺失

#### 4. `lgs_clientstock` 字段注释与字段名矛盾

```sql
MonthAllocationStoreNum Nullable(Int32) -- 期末库存,
MonthEndStock Nullable(Int32) -- 盘点库存,
ChangedStock Nullable(String) -- 实际库存,
```

**问题**：

| 字段 | 字段名含义 | 注释 |
|------|-----------|------|
| `MonthAllocationStoreNum` | 本月调拨数 | `期末库存` |
| `MonthEndStock` | 月末库存 | `盘点库存` |
| `ChangedStock` | 变更库存 | `实际库存` |

三个字段的注释与字段名之间存在矛盾。LLM 无法判断哪个字段才是真正的"期末库存"、"当前库存"。评估中 Q-P02、W08 等题目受此影响。

**建议**：修正注释以匹配实际字段含义，例如：

```sql
MonthAllocationStoreNum Nullable(Int32) -- 本月调拨/分配数量,
MonthEndStock Nullable(Int32) -- 月末库存（期末库存），当前库存请用此字段,
ChangedStock Nullable(String) -- 库存变更记录（文本），非数值字段,
```

---

#### 5. `mka_integraldetails` 收支判断有两个维度

```sql
Points Nullable(Int32) -- 积分值(正=收入, 负=支出),
PointType Nullable(Int32) -- 积分类型: 0=收入(扫码积分), 1=支出(积分兑换),
```

**问题**：两个字段都能判断收入/支出，但用的是不同的体系（数值正负号 vs 枚举值）。标准 SQL 用 `PointType`，但 LLM 可能用 `Points > 0` 来判断，导致统计范围不一致（Q-050 受影响）。

**建议**：在 `Points` 注释中明确说明：
```
积分值(正=收入, 负=支出) — 注意：若需区分收入/支出类型应优先使用 PointType 枚举，而非正负号判断
```

---

#### 6. `lgs_clientallocationdetails` 与 `lgs_allocationdetails` 无法区分

| 表 | COMMENT（当前） | 实际业务含义 |
|----|----------------|-------------|
| `lgs_clientallocationdetails` | **无** | 经销商之间的调拨 |
| `lgs_allocationdetails` | **无** | 仓库之间的调拨 |

**问题**：两张表都没有 COMMENT，字段结构极其相似（`BillDate`、`BatchCode`、`GoodsCode`、`FactNum`...）。唯一的区别是前者用 `ClientId/OutClientId`（经销商维度），后者用 `DepotId/OutDepotId`（仓库维度）。LLM 在 Q-W04（仓库调拨）时无法确定该选哪个。

**建议**：
```sql
-- lgs_clientallocationdetails  COMMENT '经销商间调拨明细表（ClientId=收货方, OutClientId=发货方）'
-- lgs_allocationdetails        COMMENT '仓库间调拨明细表（DepotId=收货仓库, OutDepotId=发货仓库）'
```

---

#### 7. `bis_client` 与 `lgs_clients` 都自称"经销商主表"

```sql
-- bis_client    COMMENT '经销商主表'
-- lgs_clients   COMMENT '经销商主表（lgs端）'
```

**问题**：两个"经销商主表"，LLM 无法区分什么场景用哪个。Q-W09 中标准 SQL 用 `lgs_clients`（因为出库数据在 lgs 侧），但 AI 选了 `bis_client`。

**建议**：
```sql
-- bis_client  COMMENT '经销商主表（营销/会员业务侧）— 用于活动、积分、会员等业务场景的经销商维度'
-- lgs_clients COMMENT '经销商主表（物流仓储侧）— 用于库存、出入库、调拨等物流场景的经销商维度'
```

---

### 🟢 低风险问题

#### 8. `mka_member_ownership_record.Content` JSON 字段不透明

```sql
Content Nullable(String) -- 变更内容(JSON,含新旧渠道值)
```

Q-073 要求找"发生过归属变更的门店"，但变更详情全在 `Content` JSON 中，DDL 没有给出 JSON 结构示例。LLM 不知道里面有什么字段，评估中甚至幻觉出 `mka_orderchange` 表。

**建议**：
```sql
Content Nullable(String) -- 变更内容(JSON)，示例: {"OldStoreId":123,"NewStoreId":456,"OldClientCode":"C001","NewClientCode":"C002"}
```

---

#### 9. `mka_memberses.PromoterUserId` COMMENT 误导 JOIN 方向

```sql
PromoterUserId Nullable(Int32) -- 归属导购ID,关联Promoter表,
```

COMMENT 写"关联Promoter表"暗示 LLM 需要 JOIN 才能获取导购信息。但 Q-025 "导购名下会员"的标准答案仅用 `mka_memberses` 单表聚合即可。

**建议**：
```sql
PromoterUserId Nullable(Int32) -- 归属导购ID，可直接按此字段 GROUP BY 统计导购名下会员数（如需导购名称等信息再关联 mka_promoters）
```

---

#### 10. `lgs_clientexitstoreorderdetails` 术语"退库" = "退货"

所有字段注释都用"退库"一词（C# 遗留），但业务问题是问"退货率/退货数量"。LLM 需要在"退库=退货"之间做概念映射。

**建议**：在表 COMMENT 中建立术语对应：
```
'经销商退货/退库明细表 — 业务上"退库"="退货"，均为经销商退回产品的记录'
```

---

#### 11. `mka_promoters` 积分字段重复

```sql
TotalPoints Nullable(Int32) -- 累计积分,
TotalIntegral Nullable(Int32) -- 累计积分,
UsePoints Nullable(Int32) -- 已用积分,
UsedIntegral Nullable(Int32) -- 已用积分,
```

`TotalPoints`/`TotalIntegral`、`UsePoints`/`UsedIntegral` 两对字段含义相同但名称不同，LLM 不确定用哪个。

---

## 第三部分：改进建议汇总

### P0（立即修复，影响准确率 >20%）

1. **`domain_prompt` 去硬编码**：将硬编码的业务规则迁移到向量知识库 documentation
2. **`_supplemental_tables` 过滤条件修正**：改为宽松的正则匹配
3. **`afe_scanqrcode_record` COMMENT 修正**：明确标注"营销扫码，非防伪码查询"
4. **5 张 lgs 明细表补充 COMMENT**

### P1（影响准确率 5-15%）

5. **`bis_store` COMMENT 修正**：标注"组织架构门店注册表"并说明与业务表门店字段的关系
6. **`lgs_clientstock` 字段注释修正**：解决字段名与注释矛盾
7. **`bis_client`/`lgs_clients` COMMENT 区分**：明确营销侧 vs 物流侧
8. **`lgs_clientallocationdetails`/`lgs_allocationdetails` COMMENT 区分**：经销商调拨 vs 仓库调拨

### P2（改善优化）

9. 补充 `mka_member_ownership_record.Content` JSON 示例
10. 修正 `mka_memberses.PromoterUserId` COMMENT 引导方向
11. 统一"退库/退货"术语
12. 补充 `lgs_fakeqrecs` 字段枚举值说明
