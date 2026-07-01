# Text2SQL 业务知识与表结构检索代码审查报告

**审查范围**：`text2sql-backend/routers/chat.py` 及其关联模块的 TEXT2SQL 问答流程  
**审查重点**：业务知识检索、表结构（DDL）检索相关的 BUG 与潜在问题

---

## 🔴 严重问题

### 1. `extract_table_names_from_ddl` 无法处理 schema-qualified 表名，导致 DDL 去重错误丢失表结构

**位置**：`text2sql-backend/services/rag_retriever.py:180-192`

```python
r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?"
```

**问题描述**：
该正则只能匹配单个标识符。如果 DDL 语句为 `CREATE TABLE db.my_table (...)`，提取结果会是 `db` 而非 `my_table`。

**影响**：
`hybrid_retrieve_ddl` 中的 `seen_tables` 去重逻辑会基于错误的表名去重。如果多个表属于同一个 schema（如 `db.users` 和 `db.orders`），都会被误认为表名 `db`，导致**仅保留第一个 DDL，其余表结构被静默丢弃**，最终生成 SQL 时因缺少关键表结构而出错。

**修复建议**：
修改正则表达式以支持 `schema.table` 格式，或在提取后统一调用 `_normalize_sql_table_name` 逻辑处理带点号的表名。

---

### 2. 复杂引擎子任务 DDL 检索未使用混合检索增强，召回质量显著降级

**位置**：`text2sql-backend/routers/complex_engine.py:530`

```python
related_ddl = self.tenant_vn.get_related_ddl(query) or ""
```

**问题描述**：
`chat.py` 主流程中使用了 `hybrid_retrieve_ddl`（向量 + 关键词混合检索）来增强 DDL 召回：

```python
vector_related_ddl = tenant_vn.get_related_ddl(actual_search_query)
ddl_corpus = _load_ddl_docs_from_training_data(tenant_vn)
related_ddl = hybrid_retrieve_ddl(
    query=actual_search_query,
    vector_ddl=vector_related_ddl or "",
    ddl_corpus=ddl_corpus,
    max_items=8,
)
```

但 `complex_engine.py` 的 `execute_single_sub_task` **直接调用原始的 Vanna 向量检索**，没有关键词 fallback 和混合重排序。

**影响**：
当向量检索召回不足时（尤其是问题表述与 DDL 文本语义差异较大时），子任务可用的表结构会远少于主流程，导致 SQL 生成质量下降，甚至出现"猜表猜字段"的情况。

**修复建议**：
在 `complex_engine.py` 中复用 `hybrid_retrieve_ddl`，传入 `ddl_corpus` 做混合检索增强。

---

### 3. 复杂引擎子任务缺失规则表名强校验

**位置**：`text2sql-backend/routers/complex_engine.py:561-576`

```python
pipeline_result = run_sql_generation_pipeline(
    # ...
    forced_table_candidates=None,  # <-- 未传入
    # ...
)
```

**问题描述**：
`chat.py` 主流程会根据命中的强规则（含"必须/只能/务必"等词）提取 `forced_table_candidates`，并传入 `run_sql_generation_pipeline` 进行表名校验。但复杂引擎的子任务**完全没有传入此参数**。

**影响**：
如果业务规则强制要求"必须使用 `fls_firstbuy_member` 表判断首购"，子任务生成的 SQL 若使用了错误的表（如 `mka_memberses`），**不会被拦截**，直接通过校验执行，产生数据口径错误。

**修复建议**：
将主流程中提取的 `forced_table_candidates` 也传入复杂引擎的 `run_sql_generation_pipeline` 调用中。

---

### 4. `tenant_vn.get_related_documentation` 临时替换存在并发竞争风险

**位置**：`text2sql-backend/routers/chat.py:1711-1737`、`2232-2233`

```python
original_get_docs = tenant_vn.get_related_documentation
# ...
tenant_vn.get_related_documentation = filtered_get_docs
try:
    # ...
finally:
    tenant_vn.get_related_documentation = original_get_docs
```

**问题描述**：
`tenant_vn` 是**进程内单例**，所有并发请求共享同一实例。请求 A 临时替换方法后，在 `finally` 恢复前，请求 B 可能也进入此代码块，导致：
- 请求 B 使用了请求 A 的 `filtered_get_docs`（可能捕获了错误的 `username`）
- 请求 A 在 `finally` 中恢复时，可能把请求 B 的设置覆盖掉

**影响**：
多用户并发提问时，业务规则检索可能发生**越权泄漏**（用户 A 看到了用户 B 的个人规则 `[USER:xxx]`）或检索失效（规则过滤逻辑被意外恢复）。

**修复建议**：
避免运行时 monkey-patch `tenant_vn`。应通过依赖注入或上下文对象传递增强后的检索逻辑，例如在 `ComplexQueryEngine` 中显式传入 `filtered_get_docs` 函数而非修改实例方法。

---

## 🟡 中等问题

### 5. 关键词语料缓存每次请求重复加载，性能开销大

**位置**：`text2sql-backend/routers/chat.py:1715-1734`

```python
def filtered_get_docs(*args, **kwargs):
    nonlocal keyword_docs_cache
    # ...
    if keyword_docs_cache is None:
        keyword_docs_cache = _load_keyword_docs_from_training_data(tenant_vn, username)
```

**问题描述**：
`keyword_docs_cache` 是 `filtered_get_docs` 闭包的局部变量。**每次请求都会创建新的闭包**，因此 `keyword_docs_cache` 永远是 `None`，`_load_keyword_docs_from_training_data` 会被反复执行。在复杂引擎场景下，`get_related_documentation` 会被调用多次，进一步放大性能问题。

**影响**：
每次问答都会全量读取 ChromaDB/训练数据，增加 I/O 和内存开销，尤其在大规模知识库下响应延迟明显增加。

**修复建议**：
将 `_load_keyword_docs_from_training_data` 的缓存提升到请求级别（如 `_run_impl` 局部变量传入），或使用 `functools.lru_cache` / 租户级缓存字典。

---

### 6. `hybrid_retrieve_rule_docs` 硬编码 score 阈值可能过滤掉有效关键词文档

**位置**：`text2sql-backend/services/rag_retriever.py:278`

```python
return [doc for score, doc in reranked if score >= 3][:max_items]
```

**问题描述**：
`score >= 3` 的阈值对于短查询过于严格。例如用户问"首购人数"：
- `_build_query_match_terms` 可能只提取到 `首购`、`人数`
- 某个规则包含"首购判定必须使用 `fls_firstbuy_member` 表"
- 关键词匹配得分可能只有 2 分（`首购` 命中 1 次，长度 2）
- 该文档会被过滤掉，即使它包含关键业务规则

虽然向量检索的文档有 +8 分保底，但**纯关键词补充召回的文档容易被误杀**。

**影响**：
部分应被召回的关键业务规则（尤其是向量检索未命中、但关键词可匹配的规则）会被静默丢弃。

**修复建议**：
将 `score >= 3` 改为可配置参数（如 `MIN_RULE_SCORE`），或根据查询长度/term 数量动态调整阈值。

---

### 7. 租户隔离条件提取范围过大，可能误解析 prompt 中的非 DDL 文本

**位置**：`text2sql-backend/routers/chat.py:1126-1127`

```python
if enable_isolation_injection and isolation_customer_id and "CREATE TABLE" in (full_prompt or "").upper():
    isolation_eligible_tables = extract_tables_with_column_from_ddl(full_prompt)
```

**问题描述**：
`full_prompt` 是整个 LLM prompt（含指令、业务规则、DDL）。如果业务规则或指令中恰好包含 `CREATE TABLE` 字样（例如规则文档提到"禁止 CREATE TABLE"），`extract_tables_with_column_from_ddl` 会尝试从整个 prompt 中解析 DDL 块。

虽然 `create_pattern` 要求匹配 `CREATE TABLE ... (` 格式，但如果指令文本中恰好有类似格式，可能被误解析为 DDL，导致**错误的表被认定为包含 CustomerId**，进而被错误注入隔离条件。

**影响**：
某些不含 `CustomerId` 的表可能被误判为含隔离列，导致 SQL 注入多余的 `CustomerId = 'xxx'` 条件，引发执行错误。

**修复建议**：
从 `full_prompt` 中提取改为从已确定的 `related_ddl` 中精确提取，或增加更严格的 DDL 格式校验。

---

### 8. 强制刷新时向量删除逻辑存在误删风险

**位置**：`text2sql-backend/routers/chat.py:2059-2062`

```python
sql_docs = training_data[training_data['training_data_type'] == 'sql']
for index, row in sql_docs.iterrows():
    if actual_search_query in row['question']:
        tenant_vn.remove_training_data(id=row['id'])
```

**问题描述**：
使用子串匹配 `actual_search_query in row['question']`。如果 `actual_search_query` 是"会员数量"，而训练数据中有一条问题是"查询**会员数量**和销售额"，后者会被**误删**。

**影响**：
强制刷新时会意外删除不相关的历史训练数据，破坏知识库的完整性。

**修复建议**：
使用精确匹配或设置相似度阈值（如编辑距离 < 0.1），而非简单的子串包含判断。

---

## 🟢 低风险/优化项

### 9. `similar_sql_hint` 未参与缓存 key 构建

**位置**：`text2sql-backend/routers/chat.py:2137`

```python
full_prompt=final_query + similar_sql_hint,
```

**问题描述**：
`question_cache_key` 只基于 `(tenant_id, db_name, llm_id, question)`，未包含 `similar_sql_hint`。如果 RAG 相似问题召回结果不同（比如新训练了 SQL 示例），缓存中命中的旧 SQL 可能基于不同的 few-shot 上下文生成。

**修复建议**：
若需严格保证 few-shot 一致性，可将 `similar_sql_hint` 的 hash 加入缓存 key；或接受缓存带来的 slight inconsistency（通常可接受）。

---

## 修复优先级建议

| 优先级 | 问题 | 理由 |
|--------|------|------|
| **P0** | 问题 1：DDL 表名正则缺陷 | 直接导致表结构丢失，SQL 生成错误 |
| **P0** | 问题 4：并发竞争风险 | 数据安全（规则越权）+ 多用户稳定性 |
| **P1** | 问题 2：复杂引擎 DDL 检索降级 | 复杂问题场景下 SQL 准确率显著下降 |
| **P1** | 问题 3：复杂引擎缺失规则校验 | 业务规则约束失效，数据口径风险 |
| **P1** | 问题 5：关键词语料重复加载 | 性能瓶颈，影响用户体验 |
| **P2** | 问题 6：硬编码 score 阈值 | 部分规则召回不全 |
| **P2** | 问题 7：隔离条件提取范围过大 | 偶发性 SQL 注入错误 |
| **P2** | 问题 8：强制刷新误删 | 知识库数据完整性风险 |
