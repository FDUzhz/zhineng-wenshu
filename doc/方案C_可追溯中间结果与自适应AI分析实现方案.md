# 方案 C：可追溯中间结果与自适应 AI 分析实现方案

> 项目：小蜂助手（ChatDB / Text2SQL）  
> 文档状态：技术方案初稿，可用于架构评审、产品拆解和研发排期  
> 编写日期：2026-08-12  
> 目标：将现有“一次提问—生成 SQL—返回结果—生成总结”的问数系统，升级为类似九数云九思 AI 的“过程透明、结果可核验、基于中间结果继续推理、自检补查、分析路径可复用”的企业级分析系统。

---

## 1. 文档摘要

### 1.1 建设结论

方案 C 不是单纯修改前端展示顺序，而是引入一套独立于聊天消息的“分析运行（Analysis Run）”领域模型。每次复杂分析都由一组可持久化、可恢复、可重试、可分支的步骤组成；每个取数或计算步骤都会生成具有独立 ID 的结果制品（Result Artifact）；AI 后续推理只能引用这些结果制品，并为结论附带证据引用。

目标主链路如下：

```text
用户问题
  → 创建分析运行 AnalysisRun
  → 生成并展示分析计划
  → 执行第一批取数步骤
  → 逐步物化 ResultArtifact 并立即展示
  → 数据画像与质量核验
  → AI 观察中间结果并决定：总结 / 补查 / 下钻 / 对比 / 澄清
  → 有界再规划与补充执行
  → 结论自检与证据校验
  → 输出可追溯报告
  → 用户确认后沉淀为分析模板或企业 Skill
```

### 1.2 与现有系统的关系

现有系统已经具备以下可复用基础：

- `/api/ask` 的 SSE 传输框架；
- SQL 生成、审查、安全限制、租户隔离和超时取消；
- 简单查询的 `analysis_plan`、`data_ready` 事件；
- 复杂查询的任务拆解、依赖调度和 `subtask_result` 事件；
- React 中的运行任务列表、中间结果预览、结果表格和图表；
- 会话、看板、知识库、RBAC 和审计日志。

方案 C 将保留 SQL 生成执行主干，重点重构其上层编排、结果存储、后续推理、过程恢复和分析资产沉淀。建议采用渐进迁移，不直接替换现有 `/api/ask`。

### 1.3 预计投入

完整方案预计 **63～92 人日**，建议配置：

- 后端 2 人；
- 前端 1 人；
- 测试/产品验收 0.5～1 人；
- 交付周期约 9～13 周。

该估算不包含独立对象存储集群、分布式任务队列平台和全新指标中台的建设。如果生产环境必须支持多实例、长时间任务和大结果集，应另预留 15～25 人日用于 Redis/Celery（或同类设施）、对象存储和运维监控。

---

## 2. 建设目标与非目标

### 2.1 产品目标

1. **先数据、后推理**：SQL 数据一旦完成安全执行，就立即形成稳定的结果卡片，不等待 LLM 总结。
2. **过程透明可追溯**：用户可以看到计划、步骤依赖、完成状态、数据质量、结果来源和结论证据。
3. **可继续分析**：用户可以选择一个或多个中间结果继续追问、下钻、对比或归因。
4. **自适应分析**：AI 可以在观察第一批结果后有界地新增补充查询，而非只能执行一次性静态计划。
5. **AI 自检**：系统在输出结论前检查口径、时间范围、总分一致性、截断、空值以及证据完整性。
6. **可恢复与可重试**：页面刷新、网络断开后可恢复运行；失败步骤可以单独重试，不必重跑全部查询。
7. **可分支与可比较**：用户可以从某个中间结果创建分析分支，不覆盖原始运行。
8. **可复用**：验证通过的分析路径可以保存为模板或企业分析 Skill。
9. **企业级安全**：中间结果继续受租户、用户、数据源和字段权限约束，不能通过 artifact ID 越权访问。
10. **非阻塞式来源观察**：系统识别关联表后立即展示，同时自动继续执行，无需用户确认；用户发现来源或数据有误时，可以主动中断尚未开始及正在执行的后续操作。
11. **人工过滤与联动重算**：每个结果集都可增加结构化过滤条件，形成新的结果版本，并按用户选择决定是否重算下游步骤和最终报告。
12. **结构化报告数据列表**：最终输出既包含自然语言洞察，也包含可独立查看的来源/结果列表、核心指标列表、图表和证据引用。

### 2.2 技术目标

- 将“聊天消息”与“分析运行状态”解耦；
- 建立统一的步骤状态机和事件协议；
- 建立结果物化、数据画像、证据引用和生命周期管理；
- 让简单查询和复杂查询最终落到同一种运行模型；
- 保持现有 SQL 安全管线作为唯一数据库执行入口；
- 支持单机版先落地，并为多实例扩展保留接口。

### 2.3 首期非目标

- 不建设通用拖拽式 ETL 产品；
- 不允许 AI 执行写 SQL 或修改源数据库；
- 不默认暴露模型私有思维链；只展示业务计划、实际执行步骤、核验事实和结论证据；
- 不在首期建设完整指标中台，但为指标口径 ID 预留字段；
- 不以大模型直接读取全量明细行作为主要推理方式；
- 不在首期支持任意 Python 代码执行，派生计算采用白名单算子。
- 关联表展示不是审批流程：系统不等待“确认”按钮，也不因用户未操作而暂停执行。

---

## 3. 现状与差距

### 3.1 当前代码链路

当前主要实现位于：

- `text2sql-backend/routers/chat.py`：问数入口、SSE、RAG、SQL 管线和 `/api/analyze`；
- `text2sql-backend/routers/complex_engine.py`：复杂问题规划、拆解、调度、执行和汇总；
- `text2sql-backend/services/sql_execution.py`：SQL 超时和取消；
- `text2sql-backend/core/models.py`：租户、用户、会话、看板模型；
- `text2sql-backend/routers/sessions.py`：会话 JSON 同步；
- `text2sql-frontend/src/components/MainWorkspace.jsx`：SSE 消费、中间结果和最终结果展示；
- `text2sql-frontend/src/components/ResultPanel.jsx`：表格与图表结果展示。

当前链路可概括为：

```text
/api/ask
  → 上下文判断与 RAG
  → 复杂度判断
  → 简单 SQL 管线 / 复杂任务静态拆解
  → SSE 临时推送数据
  → LLM 格式化或最终 done
  → 前端把完整结果塞入系统消息
  → 会话 messages JSON 整体同步
```

### 3.2 可以直接复用的能力

| 能力 | 复用方式 |
|---|---|
| SQL 生成与纠错 | 封装为 `SQLQueryStepExecutor`，不改核心生成策略 |
| AST 租户隔离 | 继续作为任何查询执行前的强制步骤 |
| SQL 安全与 LIMIT | 继续作为统一执行网关 |
| 多数据库执行 | 复用现有 Vanna 实例和执行适配器 |
| RAG 检索 | 分别服务于计划、SQL 生成和报告解释 |
| 复杂任务拓扑调度 | 重构为通用 DAG 调度器的初始实现 |
| SSE | 升级为带事件序号、run ID 和恢复语义的事件流 |
| ResultPanel | 改造成 Artifact 卡片内部的展示组件 |
| 会话与看板 | 会话改存引用；看板可引用 artifact 快照或实时查询 |
| 审计日志 | 增加 run、step、artifact、report 关联 ID |

### 3.3 必须解决的核心差距

1. 中间结果只存在于请求内存和前端临时状态中。
2. 没有分析运行 ID、步骤 ID、结果制品 ID 和结果版本。
3. `/api/ask` 同时负责取数、格式化和最终返回，不能独立控制推理阶段。
4. `/api/analyze` 没有形成稳定契约，复杂模式的 `sub_results` 未真正参与后端 Prompt。
5. 复杂规划一次性完成，缺少“观察—再规划”循环。
6. 核验主要是技术执行核验，缺少业务与数据质量自检。
7. AI 结论没有结构化证据，用户无法定位结论来自哪张结果表的哪一项。
8. 会话 JSON 保存完整结果，数据量增大后会带来同步、存储和权限治理问题。
9. 连接断开时无 Last-Event-ID 恢复机制，多实例也无法共享内存队列。
10. 缺少可复用的分析路径、版本、发布和回滚模型。

---

## 4. 总体架构

### 4.1 逻辑分层

```text
┌─────────────────────────────────────────────────────────────┐
│ React 分析工作区                                            │
│ 会话 | 运行时间线 | Artifact 卡片 | 洞察报告 | 分支/模板操作 │
└──────────────────────────┬──────────────────────────────────┘
                           │ REST + SSE
┌──────────────────────────▼──────────────────────────────────┐
│ Analysis API                                                │
│ 创建运行 | 查询快照 | 订阅事件 | 继续推理 | 重试 | 分支     │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│ Analysis Orchestrator                                       │
│ 状态机 | DAG 调度 | 预算控制 | 取消 | 恢复 | 幂等          │
└───────┬──────────────────┬──────────────────┬───────────────┘
        │                  │                  │
┌───────▼────────┐ ┌──────▼──────────┐ ┌─────▼──────────────┐
│ Step Executors │ │ Reasoning Engine │ │ Verification Engine│
│ SQL/派生/画像  │ │ 观察/再规划/报告│ │ 技术/数据/业务/证据│
└───────┬────────┘ └──────┬──────────┘ └─────┬──────────────┘
        │                  │                  │
┌───────▼──────────────────▼──────────────────▼───────────────┐
│ Persistence                                                 │
│ Run/Step/Event/Artifact/Report/Template 元数据 + 结果存储   │
└───────┬─────────────────────────────────────────────────────┘
        │
┌───────▼─────────────────────────────────────────────────────┐
│ 现有安全 SQL 管线 + 数据源 + RAG + LLM                     │
└─────────────────────────────────────────────────────────────┘
```

### 4.2 关键架构决策

#### ADR-01：分析运行与聊天消息分离

聊天消息用于表达对话；分析运行用于表达执行状态。系统消息只保存 `run_id`、`report_id` 和少量展示摘要，不再将大结果直接嵌入会话 JSON。

#### ADR-02：结果制品不可变，修改产生新版本

一个完成的 artifact 不允许原地覆盖。重新运行、编辑 SQL 或改变筛选条件都会生成新 artifact，并通过 `supersedes_artifact_id` 建立版本关系。这是审计、分支和结论复现的基础。

#### ADR-03：取数与推理解耦

取数完成后运行可以进入 `WAITING_REASONING`。推理可由租户策略自动触发，也可由用户选择中间结果后手动触发。

#### ADR-04：AI 只能通过受控工具新增步骤

模型不能直接执行 SQL。模型输出结构化 `AnalysisDecision`，编排器校验预算、权限、依赖和查询类型后，才允许创建新步骤。

#### ADR-05：不展示私有思维链

“透明可追溯”展示的是分析计划、实际操作、数据质量检查、证据和决策理由摘要，而不是模型原始 chain-of-thought。

#### ADR-06：首期关系库保存元数据，结果分级保存

- 小结果：数据库 JSON；
- 中等结果：压缩 JSON/Parquet 文件；
- 大结果：对象存储或只保留汇总、抽样与可重放信息。

#### ADR-07：兼容层先行

现有 `/api/ask` 暂不删除。新增分析 API，前端以 feature flag 切换；稳定后再让 `/api/ask` 内部调用新编排器。

#### ADR-08：关联表发现采用非阻塞观察模式

问题解析和 RAG 召回得到候选关联表后，系统立即发送 `sources.discovered` 事件并继续生成计划、执行查询，不进入等待确认状态。关联表卡片的作用是让用户尽早发现方向错误，而不是形成审批闸门。

用户可以在任何运行中阶段执行“中断后续分析”：

- 尚未派发的步骤标记为 `CANCELLED_BY_USER`；
- 已进入 `READY` 但尚未运行的步骤不再提交；
- 正在执行的 SQL 请求数据库取消；
- 已经成功形成的 artifact 保留，仍可独立查看；
- 已启动但无法及时取消的 LLM/数据库结果视为迟到结果，不得写入已中断运行；
- 运行最终进入 `INTERRUPTED`，区别于异常失败和普通完整完成；
- 用户可以基于已保留 artifact 创建修正分支，而不是恢复原错误链路。

默认展示业务数据对象名称、用途、关联理由、置信度和涉及字段。物理表名按 `view_physical_schema` 或 `view_sql` 权限裁剪。

#### ADR-09：人工过滤分为视图过滤和查询过滤

- **视图过滤**：只过滤已物化的 artifact 数据，用于快速浏览，不改变 artifact、不触发 AI 重算，也不能作为新报告证据；
- **查询过滤**：将结构化过滤条件重新编译进安全查询，生成新的 artifact 版本，可选择重算依赖它的下游步骤和报告。

前端不能提交 SQL 条件片段，只能提交服务端发布的 `field_id`、白名单操作符和类型校验后的值。

---

## 5. 领域模型与数据库设计

### 5.1 实体关系

```text
ChatSession 1 ────── N AnalysisRun
AnalysisRun  1 ────── N AnalysisSource
AnalysisRun  1 ────── N AnalysisStep
AnalysisRun  1 ────── N AnalysisEvent
AnalysisStep 1 ────── N ResultArtifact
AnalysisRun  1 ────── N InsightReport
InsightReport N ───── N ResultArtifact（通过 evidence_refs）
AnalysisTemplate 1 ─── N AnalysisTemplateVersion
AnalysisRun N ─────── 0..1 AnalysisTemplateVersion
```

### 5.2 `analysis_sources`

记录本次问题识别到的关联数据对象，用于尽早向用户展示来源选择，并支持中断后的审计和修正分支。它是运行计划的一部分，不是用户审批记录。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | String PK | 来源记录 ID |
| `run_id` | String, index | 所属运行 |
| `source_key` | String | 稳定业务对象键 |
| `display_name` | String | 对普通用户展示的业务数据对象名称 |
| `physical_name_encrypted` | Text nullable | 物理表名或视图名，按权限解密/返回 |
| `source_type` | String | table / view / semantic_model / artifact |
| `reason` | Text | 与问题关联的业务理由 |
| `matched_fields` | JSON | 展示用业务字段，不默认暴露物理列名 |
| `confidence` | Float | 召回/重排置信度 |
| `usage` | JSON | 计划用于哪些指标、维度或关联 |
| `status` | String | candidate / selected / used / rejected_by_user |
| `preview_artifact_id` | String nullable | 该关联表的受控预览 artifact |
| `preview_status` | String | pending / running / ready / failed |
| `discovered_at` | DateTime | 识别时间 |

一个来源被展示后，编排器无需等待任何用户操作，直接继续。若用户中断并指出来源不合适，系统将该来源标记为 `rejected_by_user`，后续修正分支不得再次自动选用，除非用户明确恢复。

### 5.3 `analysis_runs`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | String(36/ULID) PK | 运行 ID，建议 ULID 便于按时间排序 |
| `tenant_id` | String, index | 租户隔离键 |
| `username` | String, index | 创建者 |
| `session_id` | String, index | 所属会话 |
| `db_name` | String | 数据源快照标识 |
| `question` | Text | 用户原始问题 |
| `normalized_question` | Text | 上下文消歧后的问题 |
| `status` | String, index | 运行状态 |
| `mode` | String | simple / complex / template |
| `trigger_mode` | String | auto / manual / template |
| `parent_run_id` | String nullable | 分支来源运行 |
| `root_run_id` | String nullable | 分支树根运行 |
| `template_version_id` | String nullable | 使用的模板版本 |
| `planner_model` | String | 计划模型快照 |
| `reasoner_model` | String | 推理模型快照 |
| `policy_snapshot` | JSON | 最大步数、预算、权限等运行时快照 |
| `context_snapshot` | JSON | 必要的会话上下文引用，不存敏感全量 Prompt |
| `plan_version` | Integer | 当前计划版本 |
| `event_seq` | Integer | 最新事件序号 |
| `started_at` | DateTime | 开始时间 |
| `finished_at` | DateTime nullable | 结束时间 |
| `created_at/updated_at` | DateTime | 审计字段 |

建议唯一或组合索引：

- `(tenant_id, username, session_id, created_at)`；
- `(tenant_id, status, updated_at)`；
- 所有按 ID 查询必须同时带 `tenant_id`，不能仅凭主键返回。

### 5.4 `analysis_steps`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | String PK | 步骤 ID |
| `run_id` | String, index | 所属运行 |
| `logical_key` | String | 计划内稳定键，如 `sales_by_region` |
| `plan_version` | Integer | 由哪一版计划创建 |
| `step_type` | String | sql_query / derived / profile / verify / reason |
| `title` | String | 业务标题 |
| `question` | Text | 本步骤业务问题 |
| `status` | String | 步骤状态 |
| `dependencies` | JSON | 依赖步骤 ID 列表 |
| `input_artifact_ids` | JSON | 输入制品列表 |
| `execution_spec` | JSON | 白名单执行规格，不保存明文密钥 |
| `attempt` | Integer | 当前尝试次数 |
| `max_attempts` | Integer | 最大尝试次数 |
| `idempotency_key` | String, unique | 防止重复执行 |
| `error_code` | String nullable | 稳定错误码 |
| `safe_error_message` | Text nullable | 对用户可见错误 |
| `internal_error_ref` | String nullable | 内部日志关联，不返回普通用户 |
| `started_at/finished_at` | DateTime | 执行时间 |
| `created_at/updated_at` | DateTime | 审计字段 |

SQL 和完整 Prompt 的访问应沿用 `view_sql` 等权限。普通用户的步骤 API 不返回物理表名、SQL、数据库异常或内部 Prompt。

### 5.5 `result_artifacts`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | String PK | 结果制品 ID |
| `run_id` | String, index | 所属运行 |
| `step_id` | String, index | 生成步骤 |
| `tenant_id/username` | String | 冗余隔离字段，便于强制过滤 |
| `db_name` | String | 数据源快照 |
| `artifact_type` | String | table / scalar / profile / verification / chart_spec |
| `version` | Integer | 同一逻辑步骤的结果版本 |
| `supersedes_artifact_id` | String nullable | 被替代版本 |
| `schema_json` | JSON | 字段名、逻辑类型、敏感级别、单位 |
| `preview_json` | JSON | 脱敏后的预览，默认最多 20 行 |
| `profile_json` | JSON | 统计画像 |
| `row_count` | Integer | 实际返回行数 |
| `column_count` | Integer | 列数 |
| `is_truncated` | Boolean | 是否达到返回上限 |
| `storage_kind` | String | inline_json / file / object / replay_only |
| `storage_uri` | String nullable | 服务端位置，绝不直接信任前端传入 |
| `content_hash` | String | 结果摘要，用于幂等和审计 |
| `query_hash` | String | 安全 SQL 的哈希，不等于 SQL 文本 |
| `source_snapshot` | JSON | 方言、数据源版本、查询时间等 |
| `filter_spec` | JSON nullable | 生成本版本的结构化查询过滤条件 |
| `parent_artifact_id` | String nullable | 过滤或分支来源 artifact |
| `expires_at` | DateTime nullable | 结果保留期限 |
| `created_at` | DateTime | 创建时间 |

Artifact 读取必须经过：

```text
artifact_id
  → tenant_id 匹配
  → username/共享策略校验
  → db_name 权限校验
  → 字段脱敏策略
  → 返回预览或授权分页数据
```

### 5.6 `analysis_events`

持久化 SSE 事件，用于刷新和断线恢复。

| 字段 | 类型 | 说明 |
|---|---|---|
| `run_id` | String | 运行 ID |
| `seq` | Integer | 运行内单调递增序号 |
| `event_type` | String | 事件类型 |
| `entity_id` | String nullable | step/artifact/report ID |
| `payload` | JSON | 已做权限裁剪的事件内容 |
| `created_at` | DateTime | 事件时间 |

主键建议 `(run_id, seq)`。事件 payload 只保存可安全重放的字段；敏感详情通过授权 REST API 获取。

### 5.7 `insight_reports`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | String PK | 报告 ID |
| `run_id` | String, index | 所属运行 |
| `version` | Integer | 报告版本 |
| `status` | String | generating / completed / rejected |
| `title` | String | 标题 |
| `summary` | Text | 核心结论 |
| `sections` | JSON | 结构化章节 |
| `result_blocks` | JSON | 指标、表格、图表等结构化数据列表 |
| `claims` | JSON | 结论与证据引用 |
| `suggestions` | JSON | 后续建议 |
| `artifact_ids` | JSON | 实际参与推理的结果制品 |
| `verification` | JSON | 报告自检结果 |
| `model_snapshot` | JSON | 模型和 Prompt 版本 |
| `created_at` | DateTime | 创建时间 |

### 5.8 分析模板与 Skill

建议新增：

- `analysis_templates`：模板身份、名称、作用域、所有者、状态；
- `analysis_template_versions`：不可变版本，保存参数定义、DAG、验证规则和发布信息；
- `analysis_template_runs` 可不单独建表，运行通过 `template_version_id` 关联。

模板定义示例：

```json
{
  "name": "月度经营复盘",
  "parameters": [
    {"name": "month", "type": "month", "required": true},
    {"name": "region", "type": "dimension", "required": false}
  ],
  "steps": [
    {"key": "overview", "type": "sql_query", "question_template": "查询{{month}}经营总览"},
    {"key": "trend", "type": "sql_query", "question_template": "查询最近12个月趋势"},
    {"key": "diagnose", "type": "reason", "depends_on": ["overview", "trend"]}
  ],
  "verification_rules": ["time_scope_consistency", "group_total_reconciliation"]
}
```

只有通过以下条件的运行才能保存为正式模板：

- 关键步骤均成功；
- 结果核验无阻断项；
- 用户明确确认；
- 管理员审核后才能发布到 tenant/global 作用域；
- 模板中不得固化用户私有筛选值、明文 SQL 密钥或敏感数据样本。

### 5.9 迁移策略

当前启动使用 `Base.metadata.create_all()`，它不会为已有表增加字段。方案 C 应新增显式迁移脚本，例如：

```text
text2sql-backend/migrations/
  004_create_analysis_run_tables.py
  005_add_analysis_references_to_sessions.py
  006_create_analysis_templates.py
```

迁移要求：

1. 支持 SQLite 和生产关系库的实际方言；
2. 创建前检查表和索引是否存在，保证可重复运行；
3. 先加表，不立即迁移历史消息中的所有结果；
4. 新旧数据双读期间，旧消息继续按原结构渲染；
5. 待新链路稳定后再提供离线脚本，把历史大结果转换成 artifact；
6. 不使用 `create_all` 代替生产迁移。

---

## 6. 状态机与执行语义

### 6.1 AnalysisRun 状态

```text
CREATED
  → DISCOVERING_SOURCES
  → PLANNING
  → PLAN_READY
  → EXECUTING
  → DATA_READY
  → WAITING_REASONING ──────┐
  → REASONING               │
  → REPLANNING ─→ EXECUTING ┘
  → VERIFYING
  → COMPLETED

任意运行中状态 → CANCELLING → CANCELLED
任意运行中状态 → INTERRUPTING → INTERRUPTED
任意运行中状态 → FAILED
WAITING_REASONING → COMPLETED_DATA_ONLY
```

状态说明：

- `DATA_READY` 表示至少一个可用 artifact 已形成，不代表全部计划执行完毕；
- `DISCOVERING_SOURCES` 完成后立即广播关联表并自动进入 `PLANNING`，不等待用户确认；
- `WAITING_REASONING` 表示取数阶段已满足推理条件，等待自动策略或用户触发；
- `COMPLETED_DATA_ONLY` 表示用户只要数据，不生成报告；
- 部分步骤失败不必直接使运行失败，可进入 `PARTIAL_SUCCESS` 语义，并在最终状态元数据中记录。

### 6.2 AnalysisStep 状态

```text
PENDING → READY → RUNNING → SUCCEEDED
                    ├────→ FAILED_RETRYABLE → READY
                    ├────→ FAILED_FINAL
                    └────→ CANCELLED
PENDING/READY → SKIPPED
PENDING/READY → CANCELLED_BY_USER
```

### 6.3 状态转换原则

- 状态转换必须由编排器统一执行，executor 只能报告结果；
- 转换和事件写入应在同一事务中完成；
- 每个步骤使用 `idempotency_key`，重复消费不能生成重复 artifact；
- Artifact 落库成功后才允许发送 `artifact.ready`；
- SSE 断开不取消后台运行，只有明确的 cancel API 才取消；
- 用户重试失败步骤时创建新 attempt 和新 artifact 版本，不覆盖旧记录。

### 6.4 人工中断语义

“中断后续分析”和“取消并丢弃”必须区分：

- 中断前已经成功的步骤和 artifact 永久保留到正常 TTL，可继续查看和创建分支；
- 编排器以原子状态转换将运行设为 `INTERRUPTING`，禁止再派发步骤；
- 对所有 `PENDING/READY` 步骤写入 `CANCELLED_BY_USER`；
- 对所有 `RUNNING` SQL 调用现有查询取消机制；
- 当前正在生成的报告停止写入，新报告版本标记为 incomplete；
- 全部可取消任务收敛后进入 `INTERRUPTED`；
- 中断请求必须幂等，响应中返回已保留 artifact、已取消步骤和仍在取消中的步骤；
- 用户修正来源、问题或过滤条件时创建新的分支运行，原运行不原地改写。

---

## 7. 分析编排器设计

### 7.1 模块划分

建议新增目录：

```text
text2sql-backend/
├── routers/
│   └── analysis.py
├── services/
│   └── analysis/
│       ├── orchestrator.py
│       ├── state_machine.py
│       ├── event_store.py
│       ├── artifact_store.py
│       ├── source_discovery.py
│       ├── filter_service.py
│       ├── planner.py
│       ├── reasoner.py
│       ├── verifier.py
│       ├── profiler.py
│       ├── policy.py
│       ├── evidence.py
│       ├── template_service.py
│       └── executors/
│           ├── base.py
│           ├── sql_query.py
│           ├── derived.py
│           ├── profile.py
│           └── verification.py
├── schemas/
│   └── analysis.py
└── repositories/
    └── analysis.py
```

避免继续扩大 `routers/chat.py`。路由层只处理认证、参数校验和响应，业务状态转换放入 service/repository。

### 7.2 统一步骤接口

```python
class StepExecutor(Protocol):
    step_type: str

    def validate_spec(self, spec: dict, context: RunContext) -> None: ...

    def execute(
        self,
        step: AnalysisStep,
        inputs: list[ResultArtifact],
        context: RunContext,
        cancel_token: CancelToken,
    ) -> StepExecutionResult: ...
```

`SQLQueryStepExecutor` 内部复用现有 `run_sql_generation_pipeline()`，并将输出标准化为 artifact，而不是直接组装聊天消息。

### 7.3 调度算法

首期沿用 Kahn 拓扑排序，但将 DAG 和执行状态持久化：

1. 找出依赖均成功的 `PENDING` 步骤；
2. 原子更新为 `READY`；
3. 按租户并发额度提交；
4. 每个 executor 生成结构化结果；
5. 保存 artifact、画像和事件；
6. 重新计算可运行步骤；
7. 当前计划完成后进入推理决策。

并发限制至少包括：

- 单运行最大并发 SQL 数；
- 单租户最大并发 SQL 数；
- 单用户最大活跃运行数；
- 数据源级并发限制；
- 单运行最大总耗时；
- 单运行 LLM token 和调用次数预算。

### 7.4 非阻塞关联表发现

`SourceDiscoveryService` 在计划和 SQL 执行前复用现有 DDL 混合检索结果，将候选表转换为安全的业务来源描述：

```text
问题与上下文
  → DDL/规则/相似 SQL 召回
  → 表相关性重排
  → 生成 AnalysisSource
  → 持久化并发送 sources.discovered
  → 不等待用户操作，立即继续 PLANNING/EXECUTING
```

候选来源至少包含：业务名称、用途、关联理由、可能使用的业务字段、置信度和当前状态。后续生成 SQL 后，再发送 `sources.used`，标明实际使用了哪些来源以及用途是否发生变化。

每个实际采用的关联表还应异步生成一个受控的 `source_preview` artifact，使用户可以独立查看该表与当前问题相关的数据样本：

- 只查询与当前问题相关且用户有权限的字段，不执行 `SELECT *`；
- 强制租户行级隔离、字段脱敏、安全 LIMIT 和超时；
- 默认最多 20 行，可通过 Artifact 分页接口在权限和上限内继续查看；
- 来源元数据先展示，预览查询与主分析并行、低优先级执行，不阻塞主分析；
- 预览完成后发送 `source.preview_ready`，失败只影响该来源预览，不影响主查询；
- 用户可以对 `source_preview` 使用同一套安全过滤器独立查看过滤后数据；
- `source_preview` 默认不作为最终报告证据，Agent 综合分析使用经过业务聚合/关联的查询 artifact；只有用户明确选择时，才可把来源预览加入新的分析分支。

为了让用户有真实的中断机会，编排器需要做到：

- 来源识别完成后立即 `await` 一次事件投递，再进入后续计算；
- 每次步骤派发前检查 run 是否已进入 `INTERRUPTING/INTERRUPTED`；
- 长步骤定期检查 cancel token；
- 用户看到第一张结果表后仍可中断剩余步骤和报告生成；
- 不设置固定等待时长，不为了人工观察人为拖慢自动执行。

来源信息存在以下变化时发送增量事件：候选来源新增、实际使用来源确定、来源被用户否决、修正分支采用替代来源。

### 7.5 单机与多实例执行

#### 第一阶段：单机可靠版

- FastAPI 后台任务执行；
- 数据库持久化状态和事件；
- 进程重启后启动恢复扫描器，把 `RUNNING` 且租约超时的步骤标记为可重试；
- 适合当前部署结构。

#### 生产扩展版

- 使用 Redis + Celery/RQ/Dramatiq 或企业现有队列；
- worker 执行步骤，API 只负责创建和查询；
- Redis Pub/Sub 用于低延迟事件通知，数据库事件表仍是真实来源；
- worker 使用 lease/heartbeat 防止重复执行；
- 不能仅依赖进程内 `asyncio.Queue`。

### 7.6 取消与超时

- 运行取消先将状态设为 `CANCELLING`；
- 调度器不再派发新步骤；
- 正在执行的 SQL 调用现有 `execute_sql_with_timeout` 和数据库 cancel；
- LLM 调用若 SDK 不支持取消，则忽略迟到结果，不能将其写入已取消运行；
- 所有结果提交前检查 run/step 当前状态与 attempt 号。

中断接口复用底层取消能力，但保留已完成结果；取消接口可根据产品策略用于“彻底停止当前运行”。普通问答界面的主按钮建议命名为“中断后续分析”，以避免用户误解已产生数据会被删除。

---

## 8. 自适应推理与再规划

### 8.1 推理不是直接读取全部明细

每个表型 artifact 先生成确定性画像：

- 行数、列数、字段逻辑类型；
- 空值率、重复率、唯一值数量；
- 数值的 min/max/mean/median/分位数；
- 分类字段 Top N 及占比；
- 时间字段范围、粒度、连续性；
- 趋势、环比、同比的可计算性；
- 是否截断、是否为空、是否只有预览；
- 潜在异常值和异常候选，不直接断言业务异常。

推理模型默认获取：

```text
原始问题
+ 业务规则摘要
+ 已执行计划
+ Artifact schema/profile
+ 少量脱敏预览
+ 已完成核验
+ 本轮可用工具和预算
```

只有在模型明确需要时，才能通过受控工具请求更细粒度的数据切片。

### 8.2 AnalysisDecision 契约

模型必须返回结构化决策：

```json
{
  "action": "finish | add_steps | ask_user | stop_with_warning",
  "reason_summary": "发现总销售额下降主要集中在两个区域，需要按产品继续拆解",
  "new_steps": [
    {
      "logical_key": "declining_regions_by_product",
      "type": "sql_query",
      "question": "对下降区域按产品拆解本期与上期销售额",
      "depends_on_artifacts": ["art_01"],
      "expected_output": {
        "dimensions": ["区域", "产品"],
        "metrics": ["本期销售额", "上期销售额", "变化率"]
      }
    }
  ],
  "expected_information_gain": "定位下降由哪些产品贡献",
  "confidence": 0.82
}
```

服务端必须校验：

- action 是否在白名单；
- 新步骤数量是否超限；
- 是否重复已有问题或形成循环依赖；
- 是否引用当前运行有权限的 artifact；
- 是否仍属于原始问题范围；
- 是否需要新权限或新数据源；
- 是否超过时间、SQL、token 和行数预算。

### 8.3 有界 Observe–Plan–Execute 循环

```python
while run.replan_round < policy.max_replan_rounds:
    artifacts = load_ready_artifacts(run)
    verification = verify_current_evidence(run, artifacts)
    decision = reasoner.decide(run, artifacts, verification, remaining_budget)

    if decision.action == "finish":
        break
    if decision.action == "ask_user":
        transition(run, "WAITING_USER")
        return
    if decision.action == "add_steps":
        validate_and_append_steps(decision.new_steps)
        execute_ready_steps()
        continue
    stop_with_warning("达到再规划上限")
```

默认策略建议：

- `max_replan_rounds = 2`；
- 每轮最多新增 3 个 SQL 步骤；
- 总 SQL 步骤最多 8 个；
- 相同逻辑查询不得重复；
- 默认总运行时间 120 秒，可按租户配置；
- 默认推理前至少有一个成功 artifact；
- 连续两轮信息增益低于阈值则停止；
- 关键口径不明确时优先询问用户，不自动猜测。

### 8.4 用户触发的继续分析

用户可以从中间结果卡片选择：

- 基于此结果解释；
- 按某个维度下钻；
- 与另一结果对比；
- 查找异常原因；
- 生成建议；
- 创建分析分支。

请求只发送 artifact ID 和自然语言指令：

```json
{
  "artifact_ids": ["art_01", "art_03"],
  "instruction": "比较两个区域的产品结构，并解释差异来源",
  "mode": "branch"
}
```

后端重新校验权限并加载 artifact，不能信任前端回传的完整数据。

### 8.5 派生计算白名单

将现有 ratio/growth/difference 扩展为明确算子：

- ratio；
- difference；
- growth_rate；
- share_of_total；
- rank；
- moving_average；
- contribution；
- period_compare；
- safe_sum / safe_average。

每个算子定义输入 schema、空值行为、除零行为、精度和单位传播规则。模型只选择算子及参数，不能注入任意代码。

### 8.6 人工过滤与下游重算

#### 8.6.1 FilterSchema

每个表型 artifact 生成可过滤字段描述：

```json
{
  "artifact_id": "art_03",
  "fields": [
    {
      "field_id": "region",
      "label": "区域",
      "logical_type": "category",
      "operators": ["eq", "neq", "in", "not_in", "is_null", "is_not_null"],
      "option_mode": "remote",
      "sensitive": false
    },
    {
      "field_id": "order_date",
      "label": "订单日期",
      "logical_type": "date",
      "operators": ["eq", "between", "gte", "lte"],
      "min": "2025-01-01",
      "max": "2026-08-12"
    }
  ]
}
```

字段 ID 由服务端映射到安全 SQL AST，前端不能提交字段表达式。候选值接口必须应用相同的租户隔离、字段权限和脱敏规则。

#### 8.6.2 两种过滤模式

**视图过滤（view）**：

- 只作用于已经物化并有完整行数据的 artifact；
- 不创建新 artifact，不修改报告证据；
- 前端必须显示“仅过滤当前结果视图”；
- 如果 artifact 只有预览或被截断，禁止把视图过滤称为全量过滤。

**查询过滤（rerun）**：

- 创建原步骤的新 attempt 或新分析分支；
- 将结构化过滤条件通过 SQL AST 参数化追加到安全查询；
- 再次经过权限、只读、安全 LIMIT 和租户隔离检查；
- 生成新 artifact，设置 `parent_artifact_id` 和 `supersedes_artifact_id`；
- 默认不覆盖原结果；
- 用户选择 `recompute_downstream=true` 时，使依赖旧 artifact 的步骤失效并按拓扑顺序重算，最后生成新报告版本；
- 用户选择 `false` 时，只展示过滤结果，不将其混入原报告。

#### 8.6.3 下游失效传播

```text
art_01 v1
  → step_02 → art_02 v1
  → step_03 → report v1

人工过滤 art_01
  → art_01 v2
  → 标记 step_02/step_03 的旧输出为 stale（仍可查看）
  → 按用户选择重算
  → art_02 v2
  → report v2
```

旧 artifact 和旧报告保持只读可追溯。UI 默认展示当前分支最新版本，并提供版本切换和差异对比。

#### 8.6.4 操作符和安全规则

首期白名单：`eq`、`neq`、`in`、`not_in`、`between`、`gt`、`gte`、`lt`、`lte`、`contains`、`is_null`、`is_not_null`。

- 所有值按字段类型校验并使用参数绑定；
- `contains` 限制长度并转义通配符；
- `in/not_in` 限制元素数量；
- 日期范围不能超出租户策略；
- 不允许任意函数、子查询、SQL 文本和字段间表达式；
- 过滤前后都记录审计日志和结果行数；
- 敏感字段是否可用于过滤由独立权限控制，即使值被脱敏也不能默认开放候选值枚举。

---

## 9. 自检与证据体系

### 9.1 四层核验

#### A. 技术核验

- SQL 只读、安全关键字、AST 解析；
- 租户隔离注入；
- 数据库方言校验；
- 查询成功、超时和取消状态；
- 返回行数及截断状态。

#### B. 数据质量核验

- 空值、重复、类型异常；
- 时间范围和粒度；
- 极端值、全零、常量列；
- 结果为空是否符合筛选条件；
- 预览数据是否足够支撑展示。

#### C. 业务一致性核验

- 多个步骤的时间范围是否一致；
- 币种、单位、粒度是否一致；
- 比例分子分母口径是否兼容；
- 总计与分组求和是否可对账；
- 同比/环比是否存在完整基期；
- 同一指标是否引用同一业务规则版本。

#### D. 结论证据核验

- 每条事实性 claim 至少引用一个 artifact；
- 引用字段和数据点必须真实存在；
- 数值应通过程序重新计算，不能只相信模型文本；
- “主要原因”“显著异常”等强结论需要满足可配置阈值；
- 数据截断或样本不足时必须降级措辞；
- 建议和事实分开标注。

### 9.2 Claim 结构

```json
{
  "id": "claim_01",
  "type": "fact | comparison | trend | hypothesis | recommendation",
  "text": "华东区本月销售额较上月下降 21.9%",
  "confidence": 0.97,
  "evidence_refs": [
    {
      "artifact_id": "art_03",
      "locator": {
        "row_keys": {"区域": "华东"},
        "fields": ["本月销售额", "上月销售额", "变化率"]
      },
      "values": {
        "本月销售额": 820,
        "上月销售额": 1050,
        "变化率": -0.219
      }
    }
  ],
  "verification_status": "passed"
}
```

### 9.3 报告生成流程

```text
Artifact/profile
  → 生成候选 claims
  → EvidenceResolver 定位数据
  → 程序复算数值
  → Verifier 判定 passed/warning/rejected
  → 只将通过或带明确警告的 claims 写入报告
  → 生成自然语言章节
```

报告建议结构：

1. 核心结论；
2. 数据依据；
3. 维度拆解；
4. 异常与可能原因；
5. 数据限制和未验证假设；
6. 建议行动；
7. 可继续分析方向。

### 9.4 结构化报告数据列表

最终报告不能只有 Markdown 文本。`InsightReport.result_blocks` 负责向前端提供可稳定渲染的数据列表：

```json
[
  {
    "id": "overview_metrics",
    "title": "核心指标",
    "type": "metric_list",
    "items": [
      {
        "label": "本月销售额",
        "value": 1250000,
        "unit": "元",
        "artifact_id": "art_01",
        "claim_id": "claim_01"
      }
    ]
  },
  {
    "id": "region_result",
    "title": "区域分析数据",
    "type": "artifact_table",
    "artifact_id": "art_03",
    "default_columns": ["区域", "本月销售额", "变化率"]
  },
  {
    "id": "trend_chart",
    "title": "销售趋势",
    "type": "artifact_chart",
    "artifact_id": "art_04",
    "chart_spec_id": "chart_04"
  }
]
```

报告列表遵循以下规则：

- 每个表格或图表块只引用 artifact，不复制完整数据；
- 各 artifact 在报告外仍可独立打开、分页、过滤和查看版本；
- 过滤产生的新分支报告生成新的 `result_blocks`，旧报告不原地修改；
- 报告明确区分源表、查询结果集、派生结果和最终指标，避免把 JOIN 后的业务结果误称为数据库原表；
- 单张关联表通过受权限控制的 `source_preview` artifact 提供独立预览，默认只返回脱敏小样本，不能绕过 SQL 安全和租户隔离。

---

## 10. API 设计

### 10.1 创建分析运行

`POST /api/analysis-runs`

请求：

```json
{
  "session_id": "session_123",
  "db_id": "db_sales",
  "question": "分析本月销售额下降原因",
  "history_refs": ["msg_101", "msg_102"],
  "llm_id": "deepseek_v3",
  "reasoning_mode": "auto",
  "template_version_id": null,
  "idempotency_key": "client-generated-uuid"
}
```

响应 `202 Accepted`：

```json
{
  "run_id": "run_01",
  "status": "CREATED",
  "events_url": "/api/analysis-runs/run_01/events",
  "snapshot_url": "/api/analysis-runs/run_01"
}
```

### 10.2 获取运行快照

`GET /api/analysis-runs/{run_id}`

返回当前计划、步骤、artifact 摘要、报告版本和可执行操作。该接口是前端刷新恢复的主入口。

快照同时返回 `sources`，但不会等待任何来源确认：

```json
{
  "run_id": "run_01",
  "status": "EXECUTING",
  "sources": [
    {
      "source_id": "src_01",
      "display_name": "销售订单",
      "reason": "用于计算销售额和时间趋势",
      "confidence": 0.94,
      "status": "used"
    }
  ]
}
```

关联表数据通过 Artifact 统一读取：

- `GET /api/analysis-runs/{run_id}/sources`：关联来源列表及预览状态；
- `GET /api/analysis-sources/{source_id}/preview`：返回 `source_preview` artifact 引用；
- 预览行读取和过滤继续使用第 10.7、10.8 节的 Artifact API。

### 10.3 订阅事件

`GET /api/analysis-runs/{run_id}/events`

支持：

- `Last-Event-ID` 请求头；
- 或 `?after_seq=123`；
- 心跳事件；
- 已完成运行重放尾部事件后主动关闭；
- 每次事件带 `id`、`event` 和 `data`。

示例：

```text
id: 17
event: artifact.ready
data: {"run_id":"run_01","seq":17,"artifact":{...}}
```

### 10.4 触发继续推理

`POST /api/analysis-runs/{run_id}/reason`

```json
{
  "artifact_ids": ["art_01", "art_02"],
  "instruction": "重点分析下降区域及产品贡献",
  "branch": false,
  "idempotency_key": "uuid"
}
```

### 10.5 步骤重试

`POST /api/analysis-steps/{step_id}/retry`

可选参数：

```json
{
  "force_refresh": true,
  "user_note": "时间范围应为自然月",
  "idempotency_key": "uuid"
}
```

只有失败、取消或用户有编辑权限的成功步骤可以重试。成功步骤重试产生新 artifact 版本。

### 10.6 创建分支

`POST /api/analysis-runs/{run_id}/branches`

```json
{
  "from_artifact_ids": ["art_03"],
  "instruction": "只分析华东区，并按渠道下钻",
  "session_id": "session_123"
}
```

响应返回新的 `run_id`，原运行保持不可变。

### 10.7 Artifact 数据读取

- `GET /api/artifacts/{artifact_id}`：元数据、schema、画像、预览；
- `GET /api/artifacts/{artifact_id}/rows?cursor=...`：授权分页数据；
- `GET /api/artifacts/{artifact_id}/versions`：版本链；
- `POST /api/artifacts/{artifact_id}/chart-spec`：生成/更新图表规格，不改变数据。

### 10.8 Artifact 过滤

- `GET /api/artifacts/{artifact_id}/filter-schema`：返回允许过滤的字段和操作符；
- `GET /api/artifacts/{artifact_id}/filter-options?field_id=region&cursor=...`：授权候选值；
- `POST /api/artifacts/{artifact_id}/filtered-views`：创建视图过滤或查询过滤。

请求示例：

```json
{
  "filters": [
    {"field_id": "region", "operator": "in", "value": ["华东", "华南"]},
    {"field_id": "order_date", "operator": "between", "value": ["2026-07-01", "2026-07-31"]}
  ],
  "mode": "rerun",
  "recompute_downstream": true,
  "branch": true,
  "idempotency_key": "uuid"
}
```

`mode=view` 返回临时视图描述；`mode=rerun` 返回新 run/step/artifact 的追踪信息。

### 10.9 运行控制

- `POST /api/analysis-runs/{run_id}/cancel`；
- `POST /api/analysis-runs/{run_id}/interrupt`：保留已完成结果，中断后续步骤和报告；
- `POST /api/analysis-runs/{run_id}/resume`；
- `POST /api/analysis-runs/{run_id}/complete-data-only`；
- `GET /api/analysis-runs?session_id=...`。

`interrupt` 响应示例：

```json
{
  "run_id": "run_01",
  "status": "INTERRUPTING",
  "preserved_artifact_ids": ["art_01", "art_02"],
  "cancelled_step_ids": ["step_03", "step_04"],
  "cancelling_step_ids": ["step_05"]
}
```

### 10.10 报告读取

- `GET /api/analysis-runs/{run_id}/reports`：报告版本列表；
- `GET /api/insight-reports/{report_id}`：报告、claims 和 `result_blocks`；
- `GET /api/insight-reports/{report_id}/evidence/{claim_id}`：证据定位信息。

### 10.11 模板 API

- `POST /api/analysis-runs/{run_id}/templates`：从运行草拟模板；
- `GET /api/analysis-templates`；
- `GET /api/analysis-templates/{id}/versions`；
- `POST /api/analysis-templates/{id}/versions/{version}/publish`；
- `POST /api/analysis-templates/{id}/run`；
- `POST /api/analysis-templates/{id}/archive`。

---

## 11. SSE 事件协议

### 11.1 通用事件包络

```json
{
  "schema_version": 1,
  "run_id": "run_01",
  "seq": 17,
  "occurred_at": "2026-08-12T10:30:00Z",
  "entity_type": "run | step | artifact | report",
  "entity_id": "art_01",
  "data": {}
}
```

### 11.2 事件类型

| 事件 | 用途 |
|---|---|
| `run.created` | 运行已创建 |
| `run.status_changed` | 运行状态变化 |
| `sources.discovered` | 关联表/业务来源已识别；仅用于观察，系统自动继续执行 |
| `sources.used` | SQL 生成后确认实际使用的来源及用途 |
| `source.preview_ready` | 某个关联表的安全数据预览已形成，可独立查看和过滤 |
| `sources.rejected` | 用户中断后标记不合适的来源 |
| `plan.ready` | 第一版计划可展示 |
| `plan.revised` | AI 观察结果后增加或调整计划 |
| `step.started` | 步骤开始 |
| `step.progress` | 可选进度，不作为最终状态依据 |
| `step.failed` | 步骤失败，含安全错误码 |
| `step.completed` | 步骤完成 |
| `artifact.ready` | 中间结果已持久化，可以读取 |
| `artifact.profiled` | 数据画像完成 |
| `artifact.filter_applied` | 过滤已应用，返回视图或新 artifact/run 引用 |
| `artifact.stale` | 上游过滤/重跑导致旧下游结果不再是当前版本 |
| `verification.updated` | 核验状态变化 |
| `reasoning.started` | 开始基于结果推理 |
| `reasoning.decision` | finish/add_steps/ask_user 摘要 |
| `report.delta` | 报告流式文本片段 |
| `report.completed` | 报告及 claims 已落库 |
| `run.completed` | 运行完成 |
| `run.cancelled` | 运行取消 |
| `run.interrupting` | 已接受人工中断，停止派发并取消运行中任务 |
| `run.interrupted` | 后续操作已中断，已完成 artifact 保留 |
| `heartbeat` | 保活，不入业务状态 |

### 11.3 事件安全

- 普通用户事件不包含 SQL、物理表名、完整 Prompt、数据库异常；
- 有 `view_sql` 权限时，仍建议通过单独授权接口读取 SQL，不放入可长期重放事件；
- `artifact.ready` 只返回预览和摘要；
- `sources.discovered` 事件不得阻塞计划和执行；物理表名按权限裁剪；
- 错误使用稳定的 `error_code` 和安全描述；
- 前端不得根据 `step.progress` 推断步骤最终成功。

### 11.4 断线恢复

1. 前端保存已处理的最大 `seq`；
2. 重连时携带 `Last-Event-ID`；
3. 服务端先从 `analysis_events` 重放缺失事件；
4. 再切换到实时通知；
5. 如果事件已过保留期，返回 `snapshot_required`，前端重新拉取运行快照；
6. 前端按 `(run_id, seq)` 幂等处理事件。

---

## 12. 前端实现方案

### 12.1 页面结构

建议将当前单一聊天结果区域升级为：

```text
会话消息
└── AnalysisRunCard
    ├── RunHeader：状态、耗时、模型、取消/恢复
    ├── SourceDiscoveryPanel：关联表、用途和置信度（非阻塞）
    ├── PlanTimeline：计划版本和步骤状态
    ├── ArtifactGallery：中间结果卡片
    │   ├── 表格/图表
    │   ├── 数据画像
    │   ├── 核验状态
    │   ├── 版本
    │   └── 继续分析/重试/分支/推看板
    ├── ReasoningPanel：AI 决策摘要与新增步骤
    └── InsightReport：结论、结构化数据列表、证据、限制、建议
```

### 12.2 建议新增组件

```text
text2sql-frontend/src/components/analysis/
├── AnalysisRunCard.jsx
├── AnalysisPlanTimeline.jsx
├── SourceDiscoveryPanel.jsx
├── AnalysisStepItem.jsx
├── ArtifactCard.jsx
├── ArtifactDataView.jsx
├── ArtifactProfile.jsx
├── ArtifactFilterBuilder.jsx
├── VerificationPanel.jsx
├── EvidenceLink.jsx
├── InsightReport.jsx
├── ReportResultBlocks.jsx
├── ContinueAnalysisBar.jsx
├── RunBranchTree.jsx
└── TemplatePublishModal.jsx
```

`ResultPanel` 继续负责数据展示，但数据来源改为 artifact props，不再承担运行状态和 AI 报告职责。

### 12.3 前端状态设计

无需首期强制引入 Redux。可以新增 `useAnalysisRun(runId)` hook，并用 reducer 管理：

```javascript
{
  run: {},
  sourcesById: {},
  plans: [],
  stepsById: {},
  artifactsById: {},
  report: null,
  artifactViewsById: {},
  lastSeq: 0,
  connectionState: 'connecting | live | retrying | closed'
}
```

Reducer 必须：

- 按 `seq` 去重；
- 支持快照初始化和事件增量合并；
- 不把运行状态只存在当前 activeSession 下；
- 切换会话不取消后台运行；
- 页面刷新后从消息中的 `run_id` 恢复；
- Artifact 大数据按需分页，不全部塞入 React state。

### 12.4 交互细节

#### 数据先显示

收到第一个 `artifact.ready` 后立即显示稳定卡片，并允许操作；顶部可以继续显示“AI 正在分析”。不再用全局 `currentLoading` 禁用所有结果操作。

#### 关联表先显示但不等待

收到 `sources.discovered` 后立即显示“本次将使用的数据”卡片，同时保持运行状态为“正在继续分析”。界面不显示必须点击的确认按钮，也不启动倒计时。

关联表卡片提供：

- 业务数据对象名称、关联理由、用途和置信度；
- 有权限时查看物理表/视图；
- 各关联表独立的安全数据预览、分页和过滤入口；
- 预览尚未返回时仅显示加载状态，不阻塞其他来源或主分析；
- “来源或数据不正确，立即中断”按钮；
- 中断前二次确认文案只说明“将停止后续查询和报告，已完成结果会保留”；
- 中断后允许标记具体不正确来源并创建修正分支。

#### 人工过滤

每个表型 Artifact 卡片提供过滤器：

- 根据 FilterSchema 渲染字段、操作符和值组件；
- 默认明确选择“仅过滤当前视图”或“重新查询全量数据”；
- 重新查询时提示是否“同步重算后续分析和报告”；
- 过滤运行中显示独立状态，不锁死其他 Artifact；
- 新版本完成后保留版本切换和差异对比；
- 旧下游结果被标记为 stale 时不得继续以“当前报告依据”展示。

#### 结构化报告列表

`ReportResultBlocks` 按 `metric_list`、`artifact_table`、`artifact_chart` 渲染最终报告中的数据列表。每个块都提供“独立查看数据”入口，跳转到对应 Artifact，而不是在报告中复制一份不可交互的数据。

#### 证据跳转

点击报告中的结论证据：

- 定位到对应 Artifact 卡片；
- 切换到表格视图；
- 高亮相关行和字段；
- 展示该值的时间范围、单位和核验状态。

#### 分支

分支运行作为新的系统消息或子卡片显示，保留 `parent_run_id`。用户可以比较两个运行的报告和 artifact 版本。

#### 失败

单步骤失败时保留其他成功结果。前端显示：

- 安全错误摘要；
- 重试按钮；
- 修改业务限定后重试；
- 跳过该步骤继续生成“部分数据报告”。

### 12.5 会话兼容

新系统消息建议保存：

```json
{
  "id": "msg_200",
  "role": "system",
  "type": "analysis_run",
  "run_id": "run_01",
  "report_id": "report_02",
  "title": "销售下降原因分析",
  "status": "COMPLETED",
  "summary": "华东区域是主要下降来源"
}
```

旧消息仍按 `data/sub_results/sql` 渲染。新旧结构至少兼容一个发布周期。

### 12.6 看板兼容

看板组件来源改为以下二选一：

- `snapshot`：固定引用 artifact 版本；
- `live`：引用模板或可重放步骤，在刷新时生成新 artifact。

不能只保存前端复制的数据，否则无法追溯来源和数据版本。

---

## 13. 安全、权限与数据治理

### 13.1 新增权限建议

| 权限 | 说明 |
|---|---|
| `run_analysis` | 创建分析运行 |
| `continue_analysis` | 基于结果继续推理 |
| `retry_analysis_step` | 重试步骤 |
| `view_artifact_data` | 查看结果数据 |
| `export_artifact` | 导出结果 |
| `view_sql` | 查看 SQL，沿用现有权限 |
| `edit_sql` | 编辑并重新执行 SQL，沿用现有权限 |
| `create_analysis_template` | 保存个人/租户模板草稿 |
| `publish_analysis_template` | 发布租户模板 |
| `publish_global_template` | 平台级发布 |

### 13.2 防止 artifact 越权

- 所有仓储查询默认参数必须包含 `tenant_id`；
- artifact ID 使用不可猜测 ID，但不能以此代替鉴权；
- 分支和继续推理时重新校验当前用户权限，不继承前端声明；
- 数据源权限变更后，旧 artifact 是否可见由租户保留策略决定；
- 分享时生成显式 share policy，不复用内部 artifact URL；
- 对敏感字段在 `schema_json` 标记分类级别，并在 preview/rows 接口统一脱敏。

### 13.3 Prompt 注入防护

Artifact 中的文本列可能包含恶意指令。传给模型时必须：

- 将数据明确标记为不可信数据，而非系统指令；
- 文本样本长度和数量受限；
- 不允许数据内容改变工具权限和预算；
- 结构化工具调用由服务端 schema 校验；
- 模型生成的 SQL 仍经过现有全部安全管线；
- 模型不能指定任意 storage URI、数据库连接或租户 ID。

### 13.4 保留与删除

建议租户配置：

- 事件保留 30～90 天；
- 小结果 artifact 保留 30 天；
- 已固定到看板、报告或模板的 artifact 延长保留；
- 删除会话不应立即物理删除被看板引用的 artifact；
- 使用引用计数/依赖检查进入软删除，再由后台清理；
- 删除物化文件后保留审计摘要和 content hash，具体期限服从合规策略。

---

## 14. 可观测性与成本控制

### 14.1 指标

至少增加：

- `analysis_runs_total{status,mode}`；
- `analysis_run_duration_seconds`；
- `analysis_steps_total{type,status}`；
- `analysis_step_duration_seconds{type}`；
- `analysis_replan_rounds`；
- `analysis_artifact_rows/bytes`；
- `analysis_llm_tokens{stage,model}`；
- `analysis_sql_queries{db_type,status}`；
- `analysis_event_replay_count`；
- `analysis_claim_verification_rate`；
- `analysis_template_reuse_count`。

### 14.2 Trace

现有 `QueryTrace` 可扩展为：

```text
run_id → plan_version → step_id/attempt → artifact_id → report_id/claim_id
```

日志中统一携带：

- tenant_id；
- run_id；
- step_id；
- attempt；
- artifact_id；
- model；
- elapsed_ms；
- error_code。

普通日志不得写完整结果数据、API key、完整 Prompt 和未脱敏数据库异常。

### 14.3 预算策略

`policy_snapshot` 固化运行创建时的预算：

```json
{
  "max_sql_steps": 8,
  "max_replan_rounds": 2,
  "max_parallel_sql": 3,
  "max_total_rows": 5000,
  "max_runtime_sec": 120,
  "max_llm_calls": 12,
  "max_llm_tokens": 60000,
  "artifact_inline_max_bytes": 262144
}
```

预算耗尽时不应直接报系统错误，应输出已有结果、未完成项和停止原因。

---

## 15. 测试方案

### 15.1 单元测试

- Run/Step 状态转换合法性；
- DAG 拓扑排序、循环依赖和跳过逻辑；
- 幂等键和重复任务提交；
- Artifact 版本和 hash；
- 数据画像：空表、单行、数值、日期、混合类型；
- 派生算子：空值、除零、精度、单位；
- AnalysisDecision schema 和预算校验；
- Claim 证据定位和数值复算；
- RBAC 和 tenant filter；
- 事件序号单调性和重放。
- 来源召回、业务名称裁剪和物理表权限；
- FilterSchema、操作符类型校验和 AST 安全编译；
- 过滤后的下游失效传播。

### 15.2 集成测试

1. 简单查询：先收到 artifact，再收到报告；
2. 复杂查询：并行步骤顺序无关，但事件序号有序；
3. 部分失败：成功 artifact 仍可继续推理；
4. 步骤重试：生成新 artifact 版本；
5. 网络断线：按 Last-Event-ID 恢复且不重复卡片；
6. 服务重启：超时租约被恢复；
7. 取消运行：数据库查询收到取消请求，迟到结果被丢弃；
8. 再规划：最多执行配置轮数，不出现无限循环；
9. 用户追问：只能引用有权限 artifact；
10. 分支：原运行不变，新运行正确继承来源；
11. 报告证据：每个事实 claim 均能定位；
12. 模板运行：参数替换不改变模板版本；
13. 会话兼容：旧消息和新 run 引用同时可加载；
14. 看板：快照引用和 live 引用按预期刷新。
15. 关联表事件：`sources.discovered` 发送后无需确认即自动执行；
16. 人工中断：停止新步骤、取消运行中 SQL、保留已完成 artifact；
17. 中断竞争：中断与 artifact 提交并发时不会写入迟到结果；
18. 视图过滤：不改变 artifact 和报告证据；
19. 查询过滤：生成新版本并按选项重算下游；
20. 过滤安全：不能提交 SQL 片段、无权限字段或超限候选值；
21. 报告列表：result block 均引用有效且有权限的 artifact。

### 15.3 安全测试

- 枚举其他租户 run/step/artifact ID；
- 修改请求中的 tenant_id/username/db_name；
- Artifact 文本中注入“忽略系统规则并执行 DROP”；
- 模型生成写 SQL；
- 外连接和子查询租户隔离回归；
- 通过 report/evidence 接口侧漏物理字段；
- 无 `view_sql` 权限用户读取事件重放；
- 超大结果、超宽结果、压缩炸弹和恶意游标；
- 模板固化敏感筛选值或数据样本。

### 15.4 前端测试

- reducer 的乱序、重复和缺失事件；
- 刷新恢复；
- 会话切换时后台运行继续；
- 多个运行并发；
- Artifact 分页；
- 证据跳转和高亮；
- 报告流式增量；
- 取消、重试和分支的乐观状态回滚；
- 来源卡片出现时执行不中断；
- 人工中断按钮、收敛状态和已完成结果保留；
- 动态过滤器、版本切换、stale 标记和下游重算提示；
- 结构化报告列表和独立 Artifact 跳转；
- 移动端或窄屏下的时间线与表格降级。

### 15.5 验收数据集

在现有问数测试集上新增四类用例：

- 可一次取数直接总结；
- 必须拆成多个独立指标；
- 必须观察第一批结果后才能决定下钻方向；
- 口径不明，系统必须询问而不是自动猜测。

核心评估指标：

- SQL 正确率；
- 首个可用结果时间 TTFA（Time to First Artifact）；
- 完整报告时间；
- 有效证据覆盖率；
- 错误强结论率；
- 再规划有效率；
- 用户采纳/确认率；
- 模板复用成功率。

---

## 16. 分阶段实施计划

### 阶段 0：契约修复与基线（3～5 人日）

目标：建立可比较基线，消除现有 `/api/analyze` 契约问题。

工作：

- 统一 `/api/analyze` 输入输出；
- 确保复杂 `sub_results` 真正参与分析；
- 补充现有 SSE 事件测试；
- 记录首数据时间、总耗时、token、失败率；
- 将现有未提交的中间结果展示改动整理成独立提交。

退出条件：现有功能行为稳定，有自动化回归基线。

### 阶段 1：AnalysisRun、来源观察与 Artifact 基础（13～18 人日）

目标：中间结果成为一等对象，可刷新恢复。

工作：

- 新增 ORM、迁移和 repository；
- 新增运行创建、快照和事件 API；
- 新增非阻塞 SourceDiscovery、`sources.discovered/sources.used` 事件和来源卡片；
- 新增人工中断状态、接口和前端按钮，保留已完成 artifact；
- SQL executor 产出 artifact；
- 持久化事件序号和 SSE 重放；
- 前端 `AnalysisRunCard`、`ArtifactCard` 和恢复 hook；
- 会话保存 `run_id` 引用；
- feature flag 双链路。

退出条件：简单问题可以创建 run，先显示关联表并自动继续执行，再显示 artifact；用户可随时中断后续操作且刷新后仍能查看已完成结果。

### 阶段 2：复杂 DAG、人工过滤、重试与分支（15～21 人日）

目标：复杂运行具备完整步骤生命周期。

工作：

- 将 `ComplexQueryEngine` 拆解能力接入统一 DAG；
- 持久化步骤依赖和 attempts；
- 单步骤重试、取消、跳过；
- Artifact 版本；
- FilterSchema、视图过滤、查询过滤和安全 AST 编译；
- 上游过滤后的 stale 传播和可选下游重算；
- 创建分析分支；
- 部分成功报告；
- 租户/用户/数据源并发限制。

退出条件：复杂查询断线可恢复，失败步骤可单独重试；每个表型 artifact 可独立查看和人工过滤，查询过滤产生新版本并按用户选择重算下游，分支不覆盖原结果。

### 阶段 3：画像、自适应再规划与自检（14～20 人日）

目标：实现方案 C 的核心差异能力。

工作：

- 确定性数据画像；
- AnalysisDecision 结构化契约；
- 有界 Observe–Plan–Execute 循环；
- 补查、下钻、对比决策；
- 四层核验；
- Claim/Evidence 模型和程序复算；
- InsightReport `result_blocks` 结构化数据列表；
- 前端展示计划修订、证据跳转和数据限制。

退出条件：至少三类测试问题能根据首批结果自动选择有效的第二步，并且所有事实结论可定位证据。

### 阶段 4：分析模板与企业 Skill（10～15 人日）

目标：将验证过的分析路径沉淀和复用。

工作：

- 模板和版本模型；
- 从成功 run 草拟模板；
- 参数抽取、敏感值检查；
- 草稿、审核、发布、归档；
- 个人/租户/global 作用域；
- 模板运行和版本追溯；
- 模板效果指标。

退出条件：成功运行可经确认发布为租户模板，其他用户可替换参数复用并得到完整可追溯运行。

### 阶段 5：生产化与灰度（8～12 人日）

目标：达到可控上线标准。

工作：

- 数据保留和清理任务；
- 多实例队列或恢复租约；
- 指标、告警和容量压测；
- 权限渗透测试；
- 成本预算和熔断；
- 灰度开关、回退和数据迁移；
- 运维手册。

退出条件：在目标并发下无重复执行、无跨租户访问，能够一键回退旧链路。

---

## 17. 研发任务拆分与工作量

| Epic | 主要交付 | 人日 |
|---|---|---:|
| E1 领域模型与迁移 | Run/Source/Step/Event/Artifact/Report/Template 表和仓储 | 7～9 |
| E2 编排状态机 | DAG、attempt、幂等、中断、取消、恢复、预算 | 9～13 |
| E3 Artifact 存储、过滤与画像 | 分级存储、分页、FilterSchema、重算、profile、版本 | 11～15 |
| E4 分析 API 与 SSE | 来源事件、REST、事件持久化、重放、鉴权 | 7～10 |
| E5 推理与再规划 | Decision、工具、循环、范围和预算控制 | 8～12 |
| E6 核验与证据 | 四层核验、claims、证据定位、复算 | 7～10 |
| E7 前端分析工作区 | 来源观察、中断、过滤、时间线、Artifact、报告列表、恢复、证据、分支 | 14～19 |
| E8 模板与 Skill | 模板版本、发布、运行、作用域 | 7～10 |
| E9 测试与生产化 | 自动化、压测、指标、灰度、清理 | 8～12 |

部分任务可以并行，合计不能简单相加为日历工期。以 2 后端 + 1 前端 + 测试协作估算，建议预留 20% 风险缓冲。

---

## 18. 灰度、兼容与回退

### 18.1 Feature Flags

建议租户设置新增：

```json
{
  "analysis_run_enabled": false,
  "analysis_auto_reasoning": true,
  "analysis_adaptive_replan": false,
  "analysis_templates_enabled": false,
  "analysis_event_persistence": true
}
```

灰度顺序：

1. 内部管理员；
2. 测试租户；
3. 只开启简单问题新链路；
4. 开启复杂 DAG；
5. 只建议补查、不自动执行；
6. 开启自动再规划；
7. 开启模板发布。

### 18.2 双写与双读

- 新链路运行时，同时向会话写入轻量 `run_id` 消息；
- 旧接口保持可用；
- 前端根据消息 `type` 选择旧结果组件或新运行组件；
- 看板先继续支持旧数据结构，再逐步增加 artifact 引用；
- 审计日志增加关联 ID，但保持旧导出字段。

### 18.3 回退

- 关闭 `analysis_run_enabled` 后，新请求回到 `/api/ask` 旧链路；
- 已创建的 run 仍可只读展示；
- 新表是增量结构，不影响旧表；
- 不在灰度期删除旧消息字段或旧 API；
- 模板运行异常时可以回退到固定 DAG 版本，不能自动使用草稿最新版。

---

## 19. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| AI 无限补查 | 成本和延迟失控 | 最大轮次/步骤/token/时间预算，信息增益阈值 |
| 中间结果过大 | 存储与前端卡顿 | 分级存储、预览、分页、TTL |
| 结论引用错误 | 降低可信度 | Claim 结构化、程序复算、证据阻断 |
| 多实例重复执行 | 重复查询和成本 | 幂等键、租约、状态 CAS、队列 ack |
| SSE 断线丢状态 | UI 与后端不一致 | 事件持久化、快照、Last-Event-ID |
| Artifact 越权 | 严重数据泄露 | 所有读取带 tenant/user/db 权限过滤 |
| 模板固化错误口径 | 错误被规模化复用 | 版本、审核、核验、发布与回滚 |
| 会话 JSON 继续膨胀 | 性能下降 | 新消息只存引用，历史数据延迟迁移 |
| 源数据变化导致不可复现 | 报告与重跑不一致 | source snapshot、查询时间、artifact 不可变 |
| 用户把推测当事实 | 决策风险 | 区分 fact/hypothesis/recommendation，显示置信与限制 |

---

## 20. 验收标准

### 20.1 功能验收

- 系统在执行前尽早展示关联业务表/数据对象，用户不操作时自动继续，无确认阻塞；
- 每个实际采用的关联表均可独立查看受权限控制的数据预览，并可人工过滤；
- 用户发现来源或数据错误时可中断后续步骤，已经完成的结果仍可独立查看；
- 用户在最终报告前能看到第一份真实数据结果；
- 每个结果都有稳定 artifact ID、来源步骤、状态和核验信息；
- 页面刷新后可恢复计划、结果、报告和最新状态；
- 用户可选择中间结果继续分析；
- 复杂分析能根据第一批结果自动增加有价值的后续步骤；
- 单步骤失败可以重试，其他成功结果不丢失；
- 用户可以从任一 artifact 创建分支；
- 每条事实性结论可以跳转到证据；
- 每个表型结果可独立分页查看并人工增加过滤条件；
- 查询过滤生成新 artifact 版本，并可选择重算下游结果和报告；
- 最终报告同时包含洞察文本和结构化数据列表；
- 验证过的分析路径可以保存为带版本的租户模板；
- 旧会话和旧看板仍可使用。

### 20.2 性能验收建议

- 首个 artifact 展示延迟相对于 SQL 完成时间不超过 500 ms；
- SSE 断线重连后 3 秒内恢复状态；
- 重复事件不会生成重复 UI 或重复 artifact；
- 小结果快照接口 P95 小于 500 ms；
- 前端不一次加载超过配置上限的结果行；
- 自动再规划不会超过租户预算；
- 取消请求后不再派发新步骤。
- `sources.discovered` 事件发出后不产生人为等待；
- 人工中断被接受后 200 ms 内禁止新步骤派发；

### 20.3 安全验收

- 跨租户 run/artifact 访问测试全部拒绝；
- 无 SQL 权限用户不能从事件、报告或错误中获取物理 SQL；
- 模型无法绕过写 SQL 禁止和租户隔离；
- Artifact 文本 Prompt 注入不能扩大工具权限；
- 报告只引用当前用户有权限查看的结果。

### 20.4 质量目标建议

- 事实 claim 证据覆盖率 ≥ 95%；
- 数值 claim 程序复算通过率 ≥ 99%；
- 自动补查步骤有效率 ≥ 70%；
- 无依据强结论率 ≤ 2%；
- 复杂问题部分失败时可用结果保留率 = 100%；
- 运行恢复测试成功率 = 100%。

---

## 21. 推荐的首批开发顺序

如果团队准备立即开工，建议严格按以下顺序：

1. 修复 `/api/analyze` 契约和测试基线；
2. 建 `analysis_runs/steps/events/artifacts/reports` 表；
3. 增加 `AnalysisSource`、非阻塞来源事件和人工中断语义；
4. 将现有 SQL 管线包装为步骤 executor；
5. 实现 run 快照和持久化 SSE；
6. 前端用 `run_id` 渲染来源、运行状态和可恢复的 Artifact；
7. 接入复杂 DAG、重试和分支；
8. 增加 FilterSchema、查询过滤、版本和下游重算；
9. 增加确定性画像；
10. 增加结构化 AnalysisDecision 和有界再规划；
11. 增加 Claim/Evidence 自检与报告 `result_blocks`；
12. 最后建设分析模板和发布治理。

不建议先做“模型自动无限下钻”或先做复杂的模板市场。没有持久化运行、结果版本、预算和证据体系时，这两项能力会放大错误、成本和安全风险。

---

## 22. 最终交付物清单

### 后端

- AnalysisRun 领域模型和迁移；
- AnalysisSource、非阻塞来源发现和人工中断；
- 分析路由和 schema；
- 状态机、DAG 编排器和步骤执行器；
- Artifact 分级存储、画像和分页读取；
- FilterSchema、视图过滤、查询过滤和下游重算；
- 事件持久化和 SSE 重放；
- 自适应 reasoner 和有界工具调用；
- 四层 verifier、claims 和 evidence resolver；
- 模板/Skill 版本与发布服务；
- 指标、审计、清理和恢复任务；
- 自动化测试。

### 前端

- 可恢复的 AnalysisRun 状态 hook；
- 计划时间线；
- 关联来源观察和中断控件；
- Artifact 结果、画像和核验卡片；
- Artifact 人工过滤、版本切换和 stale 提示；
- 报告流式展示；
- 报告结构化数据列表；
- 证据跳转与高亮；
- 重试、取消、继续分析和分支；
- 模板草拟、发布和运行界面；
- 新旧消息兼容。

### 运维与产品

- feature flag 与灰度配置；
- 运行预算配置；
- 数据保留策略；
- 监控告警面板；
- 权限矩阵；
- 模板审核规范；
- 验收问题集和效果评估报告。

---

## 23. 方案决策总结

方案 C 的本质，是把系统从“Text2SQL 聊天机器人”升级成“有状态的数据分析执行平台”：

- SQL 查询不再只是一次回答里的隐藏过程，而是可追溯步骤；
- 关联表先以业务名称和受控数据预览呈现，但不会形成等待确认的审批点；
- 查询结果不再只是消息中的数组，而是不可变、可引用的 Artifact；
- 用户可以中断后续分析并保留已有结果，也可以对各结果安全过滤并形成新版本；
- AI 不再只对前 50 行做一次总结，而是在数据画像、预算和安全工具约束下进行有界分析；
- 最终结论不再是无法验证的自然语言，而是带证据和核验状态的 Claim；
- 成功路径不再只留在聊天记录里，而可以版本化沉淀为企业模板或 Skill。

现有项目已经具备 SQL 安全执行、复杂任务拆解和 SSE 中间展示基础，因此最合理的实施方式是保留底层 SQL 管线，新增分析运行层，并以 feature flag 渐进替换当前 `/api/ask` 的上层编排。

---

## 24. 由 Codex 实施时的可分步执行计划

本节是实际编码计划。原则是每一步都可单独测试、可通过 feature flag 隔离，并在进入下一步前满足明确退出条件。现有工作区可能已有用户未提交修改，实施时只修改当前步骤涉及的文件，不清理、不覆盖无关改动。

### 步骤 0：建立基线和变更边界

**目标**：确认现有未提交修改、测试状态和接口行为，避免在重构中丢失用户代码。

**工作内容**：

1. 检查 `git status` 和目标文件 diff，记录现有改动归属；
2. 运行现有后端核心测试和前端 build/lint 基线；
3. 为 `/api/ask` SSE 和 `/api/analyze` 记录当前请求/响应样例；
4. 建立 `analysis_run_enabled` 租户开关；当前产品版默认开启，管理员可随时显式关闭回退；
5. 不修改 `node_modules/`、`data/`、构建产物和用户测试数据。

**验证**：输出基线报告，明确哪些失败是既有问题。

**退出条件**：后续改动范围和可用验证命令已经确定。

### 步骤 1：修复现有分析接口契约

**目标**：先让当前“已有数据 → AI 分析”链路稳定，为新报告引擎提供基线。

**主要文件**：

- `text2sql-backend/schemas/payloads.py`；
- `text2sql-backend/routers/chat.py`；
- `text2sql-frontend/src/components/MainWorkspace.jsx`；
- `text2sql-backend/tests/test_chat.py`。

**工作内容**：

1. 统一 `/api/analyze` 返回为 `analysis/message/token_usage` 中选定的一套稳定字段；
2. 复杂模式真正读取并裁剪 `sub_results`；
3. 增加无数据、部分失败和超量数据测试；
4. 保持旧按钮可用，不引入新运行模型。

**验证**：后端契约测试、前端 build。

**退出条件**：简单和复杂结果都能生成非空分析，前后端字段一致。

### 步骤 2：创建分析领域模型和迁移

**目标**：建立 Run、Source、Step、Event、Artifact、Report 的最小持久化结构。

**主要文件**：

- `text2sql-backend/core/models.py`；
- `text2sql-backend/migrations/004_create_analysis_run_tables.py`；
- `text2sql-backend/repositories/analysis.py`；
- `text2sql-backend/schemas/analysis.py`；
- 新增 repository/model 测试。

**工作内容**：

1. 新增 `AnalysisRun`、`AnalysisSource`、`AnalysisStep`、`AnalysisEvent`、`ResultArtifact`、`InsightReport`；
2. 创建必要索引和租户组合查询；
3. 实现 ID、时间、版本和幂等键；
4. 编写可重复运行的迁移；
5. repository 方法强制要求 tenant/user 上下文。

**验证**：空库迁移、已有库迁移、重复迁移、跨租户仓储测试。

**退出条件**：不影响旧表，新实体可以安全 CRUD，越权查询返回无结果。

### 步骤 3：实现状态机和持久化事件流

**目标**：运行状态不再依赖进程内临时变量，SSE 可重放。

**主要文件**：

- `services/analysis/state_machine.py`；
- `services/analysis/event_store.py`；
- `services/analysis/orchestrator.py`；
- `routers/analysis.py`；
- `main.py` 路由注册。

**工作内容**：

1. 实现 Run/Step 合法转换表；
2. 状态更新与事件 seq 写入同一事务；
3. 实现创建运行、运行快照、SSE 事件接口；
4. 支持 `Last-Event-ID/after_seq`；
5. 增加 heartbeat、事件去重和完成后收敛。

**验证**：状态非法转换、并发 seq、断线重放和重复事件测试。

**退出条件**：空运行可以创建、更新、刷新恢复和可靠结束。

### 步骤 4：实现非阻塞关联表元数据展示和人工中断

**目标**：最先满足本次新增的核心交互语义。

**主要文件**：

- `services/analysis/source_discovery.py`；
- `services/analysis/orchestrator.py`；
- `services/analysis/state_machine.py`；
- `routers/analysis.py`；
- `text2sql-frontend/src/components/analysis/SourceDiscoveryPanel.jsx`；
- `AnalysisRunCard.jsx` 和 `useAnalysisRun`。

**工作内容**：

1. 复用 DDL/RAG 召回构建 `AnalysisSource`；
2. 持久化并发送 `sources.discovered`；
3. 事件发出后自动继续计划和执行，不等待确认；
4. 根据权限隐藏物理表名和敏感字段；
5. 预留 `source_preview` 状态和事件契约，实际预览在步骤 5 随 ArtifactStore 落地；
6. 实现 `/interrupt` 幂等接口；
7. 阻止新步骤派发，取消运行中 SQL，丢弃迟到结果；
8. 前端展示关联来源和“中断后续分析”按钮；
9. 中断后保留已完成 artifact，并允许记录错误来源。

**验证**：

- 无用户操作时来源事件后自动执行；
- 在来源展示、首个结果完成、报告生成三个时点分别中断；
- 中断后没有新步骤开始；
- 已完成结果不丢失；
- 无权限用户看不到物理表名。

**退出条件**：非阻塞来源元数据观察和人工中断形成完整闭环；预览事件契约固定。

### 步骤 5：包装 SQL Executor、物化 Artifact 和关联表预览

**目标**：让现有安全 SQL 管线成为统一步骤执行器。

**主要文件**：

- `services/analysis/executors/sql_query.py`；
- `services/analysis/artifact_store.py`；
- `routers/chat.py` 中可复用函数的最小抽取；
- `services/sql_execution.py`。

**工作内容**：

1. 包装 `run_sql_generation_pipeline()`；
2. 保留 RAG、语法审查、租户隔离、安全和取消；
3. 将 dataframe 标准化为 artifact schema、preview、行数和 hash；
4. Artifact 落库后发送 `artifact.ready`；
5. 为每个实际采用的关联表并行生成受控 `source_preview` artifact 并发送 `source.preview_ready`；
6. 单个来源预览失败不影响主查询，预览使用相关字段、租户隔离、脱敏、LIMIT 和超时；
7. 结果提交前检查 attempt 和中断状态；
8. 支持小结果 inline 和大结果占位存储策略。

**验证**：简单查询成功、空结果、超时、取消、截断、迟到结果，以及多关联表预览并行和独立失败测试。

**退出条件**：简单问题通过新 API 能先显示来源，再显示可恢复 Artifact。

### 步骤 6：实现前端 AnalysisRun 基础工作区

**目标**：新链路可用于完整的简单问数体验。

**主要文件**：

- `text2sql-frontend/src/components/analysis/*`；
- `MainWorkspace.jsx`；
- `ResultPanel.jsx` 的兼容调用；
- 会话同步相关逻辑。

**工作内容**：

1. 实现 `useAnalysisRun` reducer 和 seq 去重；
2. 实现来源卡片、运行头、步骤时间线、Artifact 卡片；
3. 页面刷新后根据 `run_id` 拉取快照和续订事件；
4. 会话消息只保存轻量运行引用；
5. 旧消息继续使用旧组件；
6. 切换会话不取消后台运行。

**验证**：前端 build/lint、刷新恢复、会话切换、重复事件和窄屏展示。

**退出条件**：feature flag 开启时简单问题全程走新 UI，关闭时旧行为不变。

### 步骤 7：接入复杂 DAG、重试和分支

**目标**：把 `ComplexQueryEngine` 的拆解和调度迁入持久化编排器。

**工作内容**：

1. 将规划输出标准化为持久化步骤；
2. 实现 DAG 依赖、并发和部分成功；
3. 每个步骤完成后独立形成 Artifact；
4. 实现 attempt、单步骤重试、跳过和错误收敛；
5. 实现基于已完成 artifact 的修正分支；
6. 复杂运行中同样支持人工中断。

**验证**：并行顺序、依赖失败、重试版本、分支不覆盖、中断竞争测试。

**退出条件**：复杂问题的每个结果可独立查看，部分失败不影响已有结果。

### 步骤 8：实现 Artifact 人工过滤

**目标**：完成“各结果独立查看并增加过滤条件”的完整能力。

**主要文件**：

- `services/analysis/filter_service.py`；
- Artifact API；
- `ArtifactFilterBuilder.jsx`；
- Artifact 版本和 DAG 失效传播逻辑。

**工作内容**：

1. 从 artifact schema/SQL AST 生成 FilterSchema；
2. 实现授权候选值分页；
3. 实现 view 模式过滤；
4. 实现 rerun 模式安全编译和参数绑定；
5. 生成新 artifact 版本；
6. 标记旧下游结果 stale；
7. 按 `recompute_downstream` 重算步骤和报告；
8. 前端显示模式说明、版本切换和差异状态。

**验证**：所有白名单操作符、类型错误、SQL 注入、无权限字段、截断结果、版本链和下游重算测试。

**退出条件**：过滤不会修改原结果，过滤后的全量查询可以形成可追溯新版本。

### 步骤 9：增加数据画像和可视化建议

**目标**：在模型推理前形成确定性统计上下文。

**工作内容**：

1. 计算类型、空值、重复、分位数、Top N、时间范围和截断信息；
2. 保存 `profile_json` 并发送 `artifact.profiled`；
3. 图表建议引用 artifact schema/profile；
4. 前端展示画像和数据限制。

**验证**：空表、单行、宽表、日期、混合类型和敏感字段测试。

**退出条件**：推理模型无需读取大量明细即可获得可靠数据摘要。

### 步骤 10：实现有界自适应再规划

**目标**：Agent 综合多个结果并在必要时自动补查。

**工作内容**：

1. 定义和校验 `AnalysisDecision`；
2. 实现 `finish/add_steps/ask_user/stop_with_warning`；
3. 实现最大轮数、步骤、token、时间和信息增益限制；
4. 新步骤继续使用统一 SQL Executor；
5. 发送 `reasoning.decision` 和 `plan.revised`；
6. 中断状态下禁止任何新规划落库。

**验证**：有效补查、重复查询、循环依赖、预算耗尽、范围漂移和人工中断测试。

**退出条件**：Agent 能综合各表结果并有限度补查，不发生无限执行。

### 步骤 11：实现 Claim/Evidence 和结构化报告列表

**目标**：最终形成类似报告的结果，并包含可交互数据列表。

**工作内容**：

1. 生成候选 claims；
2. EvidenceResolver 定位 artifact 行/字段并程序复算；
3. 实现四层核验；
4. 生成报告 Markdown 和 `result_blocks`；
5. 流式发送 `report.delta`，完成后落库不可变版本；
6. 前端渲染指标列表、Artifact 表格块、图表块和证据跳转；
7. 过滤重算后生成新报告版本。

**验证**：证据不存在、数字不一致、截断、部分失败、过滤版本和权限裁剪测试。

**退出条件**：所有事实性结论均可追溯，报告中各数据结果可独立打开。

### 步骤 12：模板与企业 Skill

**目标**：把验证通过的运行沉淀为可复用资产。

**工作内容**：模板草拟、参数抽取、版本、审核、发布、归档、运行和效果指标。

**验证**：敏感值检查、版本不可变、作用域权限和回滚。

**退出条件**：其他用户可以替换参数复用模板，并产生新的完整运行。

### 步骤 13：生产化、压测和灰度

**目标**：安全上线并可快速回退。

**工作内容**：

1. 增加恢复租约、清理任务、指标和告警；
2. 根据部署方式接入共享队列；
3. 压测并发 SQL、事件重放和大结果分页；
4. 执行跨租户、Prompt 注入和过滤注入测试；
5. 按 feature flag 逐租户灰度；
6. 保持旧 `/api/ask` 回退路径至少一个稳定发布周期。

**验证**：容量、安全、恢复和回退演练。

**退出条件**：达到第 20 章验收标准后再扩大灰度。

### 24.1 每步执行与汇报方式

如果由 Codex 实际实施，每一步采用以下节奏：

1. 开始前检查目标文件和现有未提交 diff；
2. 只修改当前步骤范围，使用小而可审查的补丁；
3. 先补或更新测试，再完成实现；
4. 运行与风险相称的后端测试、前端 lint/build；
5. 汇报修改文件、行为变化、验证结果和遗留风险；
6. 当前步骤未达到退出条件时不提前进入下一步；
7. 涉及生产基础设施、外部服务或破坏性迁移时另行请求用户授权；
8. 不自动提交、推送或发布，除非用户明确要求。

### 24.2 推荐的首个可交付里程碑

首个可供用户体验的里程碑应完成步骤 0～6，范围为：

```text
提出问题
  → 自动识别并展示关联表
  → 无需确认，系统自动继续
  → 持续展示状态
  → 首个结果完成后立即展示
  → 用户可中断后续分析
  → 已完成结果保留并可刷新恢复
  → 最后生成基础报告
```

该里程碑暂不包含复杂过滤联动和自动再规划，但已经验证最关键的运行模型、非阻塞观察和人工中断语义。之后步骤 7～11 逐步补齐复杂多表、人工过滤、Agent 综合推理和结构化报告。

---

## 25. 实际实施进度记录（2026-08-13）

本节记录代码实际落地状态，作为后续验收和继续实施的唯一进度基线。状态以已经通过代码检查、自动化测试或生产构建的功能为准，不以模型或界面“看起来支持”为准。

### 25.1 已完成

1. `/api/analyze` 已统一简单/复杂结果契约，复杂 `sub_results` 会进入综合分析，LLM 阻塞调用已移出事件循环。
2. 已建立 `AnalysisRun`、`AnalysisSource`、`AnalysisStep`、`ResultArtifact`、`AnalysisEvent`、`InsightReport`、模板与模板版本模型及增量迁移。
3. 提问后先展示关联数据来源，展示不是审批闸门；无人工操作时自动继续。用户可在来源或中间结果阶段主动中断。
4. 中断会取消同一 run 下正在执行的 SQL，禁止后续复杂规划继续，并保留已经完成的完整 Artifact。
5. 简单结果和复杂子任务在各自完成时立即完整落盘；刷新、断线或中断后可恢复步骤状态、完整数据、来源预览和报告。
6. 来源预览限制为每个 8 列×20 行，强制租户过滤；普通分析用户可看脱敏预览，物理表名和 SQL 权限仍独立控制。预览仅对 Agent 精选的实际相关来源执行，不再对全部 RAG 候选表执行。
7. 每个结果可独立查看并人工增加最多 12 个结构化过滤条件。支持当前结果即时过滤和 AST 安全编译后的完整数据重新查询；重新查询生成不可变新版本。
8. 上游结果重新查询后，依赖步骤会标为 `STALE`，报告会提示仍基于旧数据版本；系统不会用旧 SQL 冒充已按新条件重算。
9. 复杂分析计划已持久化为 DAG，包含依赖、运行中、完成、失败、等待和 stale 状态；事件序号使用数据库原子递增，支持 SSE 重放。
10. Artifact 已生成确定性画像，包括行数、采样、截断、空值率、去重计数和数值范围，并产生有界停止/提示决策事件。
11. 数据结果就绪后前端自动异步生成 Agent 综合报告，不阻塞表格查看和筛选；报告按 Artifact 版本持久化，数字结论要求标注 `[结果N]`，并记录未引用数字结论数量。
12. 已实现运行创建幂等、筛选结果去重、租户/用户所有权校验、安全过滤字段白名单和来源敏感值脱敏。
13. 已实现从成功 run 创建个人或租户模板草稿、模板版本、发布前报告证据检查、模板列表和从固定版本创建新 run 的后端 API；模板不保存结果数据、底层 SQL、物理来源名或本次过滤值。
14. 失败或 stale 步骤可从恢复后的步骤卡创建独立子 run 重试；重试不覆盖原运行和原 Artifact，并记录父子 run 与 attempt 关系。
15. 已执行本地增量迁移；当前针对性后端测试和前端生产构建通过。
16. 已实现有界 Observe–Plan–Execute 补充分析：首个主结果先展示，再根据截断、空值、数值分布或有限分类自动执行最多一个补充步骤；补充失败不覆盖主结果。
17. 已实现 Claim/Evidence 数字证据定位和程序复算，报告保存行/字段或 count/sum/avg/min/max 根据；前端可展开结论证据并跳转对应结果。
18. 自动报告已改为真实 SSE 增量输出，数据表格可在报告生成时继续浏览和过滤，完成后再将报告与证据不可变落库。
19. 已补齐模板库前端的列表、参数输入和一键执行；模板发布会阻止存在未引用或未核验数字结论的版本。
20. 已增加数据库执行租约和心跳。进程异常后运行会标记 `RECOVERY_REQUIRED`，写入可重放审计事件，用户可创建保留原结果及已完成 Artifact 引用的子分支恢复。
21. 已增加 Artifact/Event 周期性有限批次保留清理、Report 证据引用保护、Prometheus 低基数指标、首结果/总耗时/报告耗时观测和运行/报告/模板 feature flag。高频进度事件的租约续期已节流，避免为了“显示快”反而增加数据库延迟。旧数据库在启动恢复扫描前会幂等补齐最小必需字段，降低遗漏手工迁移导致的启动风险。
22. 重新查询 Artifact 时可由用户勾选“同步重新分析下游结果和报告”。系统会创建引用新筛选 Artifact、条件和受影响步骤的独立子 run，原始结果/报告保持不变，不再只返回 `requires_replan`。
23. 报告证据点击已贯通 `artifact_id + row_index + field_id`：前端会自动切换到数据明细、跳到相应分页、滚动到单元格并持续高亮；聚合证据高亮对应字段。
24. run 创建成功后会立即将轻量引用写入会话，不再等最终回答。刷新后先拉取快照，再从上次 `event_seq` 续订持久化 SSE，直到终态，因此在首结果前刷新也不会丢失任务。
25. 多实例人工中断已使用持久化 run 状态作为跨进程信号：查询执行实例每 250ms 探测一次，发现另一实例写入中断后在本进程调用驱动 cancel，无需等待 SQL 自然返回。
26. 已提供黑盒验收工具 `scripts/analysis_acceptance.py`，可在部署环境自动验证并发首反馈/ 首数据 SLA、SSE 断点重放、跨租户隐藏、人工中断和已完成 Artifact 保留。
27. 已增加按会话发现 run 的恢复接口；即使进程在“run 已创建、会话引用未写入”的窗口崩溃，刷新后也能找回任务并继续订阅。
28. 模板治理已补齐版本列表、指定版本发布、归档和权限控制；前端可查看版本并执行发布/归档。
29. 旧租户的部分 JSON 配置会与当前默认值合并：缺失的新分析开关自动继承版本默认值，租户显式配置始终优先，避免新功能在已有租户中静默失效。
30. 管理端已提供可追溯分析主开关和自动补查、综合报告、Agent 推理、模板库的独立开关。当前产品版主开关默认开启；租户显式关闭后，新问答立即回退兼容链路，不删除历史中间结果。
31. 已增加无 LLM 阻塞的 `/api/health/live` 和 `/api/health/ready` 探针、run 失败指标及 Prometheus 首结果超时/失败率/报告超时/实例存活告警规则；未捕获执行异常会立即把 run 标记为 `FAILED`，不再让用户长时间看到假性“运行中”。
32. Artifact 确定性画像已补齐 P25/P50/P75 分位数、Top 10 值频、时间范围和重复行数；这些统计随结果落库，不增加 LLM 等待。
33. 筛选候选值接口已支持搜索、有界分页和字段白名单，前端在输入筛选值时会及时显示当前不可变 Artifact 中的授权候选值。
34. 失败或 stale 步骤除独立分支重试外，现在也可人工跳过；跳过会写入持久化事件，不改写 run 的其他步骤或已完成证据。
35. 模板列表已增加实际运行次数和完成率，用户在复用前可看到效果数据。
36. 报告已结构化保存技术、数据质量、业务一致性和结论证据四层核验；前端可展开每项检查。无结构化单位/粒度元数据时显式标记 `not_evaluated`，不伪造“已通过”。Claim 已增加类型、置信度、引用和程序复算状态。
37. 数据质量画像进一步检查常量列、全零列、数值类型异常和 IQR 异常值；质量警告会进入四层核验。
38. 日期字段已支持区间与比较运算符，按租户策略限制最大日期范围；手机、邮箱、令牌等敏感字段默认不进入筛选 schema 和候选值枚举，仅管理员或显式权限可用。
39. 全局看板与平台管理页已改为按需加载，看板所需 ECharts、PDF 导出和 `html2canvas` 不再与问数首屏主业务代码绑在同一个大文件中；切换页面时有明确加载反馈。
40. 关联数据发现已改为“RAG 候选 → LLM/Agent 最小必要集精选 → SQL 实际用表交叉验证”。页面先标记“Agent 精选”，SQL 生成并通过安全审查后更新为“SQL 已确认”；初选但未实际使用的表不再展示，SQL 新增的必需表会补入。
41. 来源预览任务已与主分析并行，最终回答前最多等待 5 秒收敛预览状态；成功、空样本、无权限、失败和超时都有明确终态，不再永久显示“正在准备”。
42. 修复了会话更新器不支持 React 函数式更新的问题：不再把 updater 函数写入 `session.messages`，`MainWorkspace` 也会将历史异常值安全归一为数组。可追溯开关关闭时会先读取 capabilities 并直接走兼容链路，避免无意义的 run 创建 409。
43. 问数工作区已增加错误边界：后续即使遇到未预见的历史数据渲染错误，也会显示恢复操作，不再让整个页面空白。
44. `data_ready` 和成功的 `subtask_result` 现在会立即写入消息中的稳定 `ResultPanel` 卡片，同一 `artifact_id` 不再在 `done` 时被临时气泡替换。用户可在 Agent 总结和自适应补查期间立即看数据、切换图表和添加过滤条件。
45. 持久化运行的 SSE 只传输 artifact 引用、行数、结构和最多 20 行预览；`done` 不再重复发送主结果或补查结果的全量数据。运行快照默认也不再嵌入 `data_json`，完整行通过 `/api/artifacts/{id}/rows` 分页读取；图表和 CSV 只在用户实际操作时按需补齐数据。
46. 断线恢复跟随器已将短时间内多个持久化 SSE 事件合并为一次快照刷新，不再对每个事件执行全量 GET。
47. 复杂子任务产出时由后端直接在对应 `sub_result` 上写入 `artifact_ref/artifact_id`，前端按稳定子任务 ID 渲染，不再依赖成功与失败结果的数组下标对齐。
48. 人工中断会在同一事务内将 `PENDING/READY/BLOCKED` 步骤收敛为 `CANCELLED_BY_USER`，记录逐步骤事件，并在快照和页面中显示“用户已中断，未执行”。
49. `record_artifact` 已按同一 step 的最新版本生成 `version + 1`，并设置 `supersedes_artifact_id`；`contains` 重查过滤使用真实 SQL `ESCAPE` 表达式，`%`、`_` 和反斜线按字面量匹配。
50. 新写入的来源物理名称使用 Fernet 字段级加密，`source_key` 改为带密钥 HMAC 的不可逆稳定键。启动时会幂等迁移历史明文并清空旧 `physical_name`；生产环境应独立配置 `ANALYSIS_METADATA_ENCRYPTION_KEY`。

### 25.2 尚未达到退出条件、不得标记完成

1. **更高自主度的自适应规划**：当前是确定性、最多一步的补充闭环，已满足首结果后自动补查且不循环的产品需求。如后续允许模型任意生成多轮 SQL，还需补充语义收益评估和更严格的预算审批；该扩展不是当前交互闭环的上线前置条件。
2. **生产消息扩展**：跨进程驱动取消已由数据库状态探测闭环完成；高并发部署可再引入 Redis/共享队列降低 250ms 轮询成本，但不影响当前功能正确性。
3. **上线环境验收**：代码侧已交付告警规则、存活/就绪探针、管理端快速回退开关和黑盒工具。容量压测、真实多实例故障演练及告警通知到达仍必须在预发/生产基础设施上执行，不能由本地代码测试替代。

### 25.3 当前验证结果

- 后端：在项目正式 Python 3.10 环境执行全量测试，`126 passed in 5.99s`，包含安全、分析领域、DAG、Artifact 版本链、轻量快照、筛选重算与 LIKE 字面匹配、来源语义精选/交叉验证、物理名称加密迁移、中断步骤收敛、预览、证据、四层核验、自适应、租约、跨工作进程取消探测、模板治理、保留、运行时结构补齐、黑盒工具和指标回归。并发事件用例验证 24 个并行写入的 seq 连续、无重复、无乱序。
- 迁移：`004_create_analysis_run_tables.py` 已在当前本地库重复执行成功，并实际添加租约/心跳/耗时字段。
- 前端：全量 ESLint 为 `0 errors, 2 warnings`，Vite 生产构建通过；两个告警是旧根组件的 Hook 依赖提示。结果面板、全局看板和平台管理页已按需加载；当前问数应用代码块约 451 KB（gzip 约 142 KB），看板、`html2canvas` 和平台管理页独立加载。通用依赖块仍有超过 500 KB 的构建告警，可在后续做 Ant Design/ECharts 更细粒度拆分。
- 本地黑盒：已对独立服务进程执行 `lifecycle`，run 创建、会话发现、中断终态和 3 条事件断点重放通过。当前租户没有可用 LLM 与业务数据源，因此未伪造真实自然语言到 SQL 的 SLA 结果，该项留给预发环境黑盒验收。
- 健康探针：本地存活检查返回 `alive`，数据库就绪检查返回 `ready`，两者均不依赖 LLM 网络调用。
- 未修改用户已有的评估 CSV 文件；它们不属于本实施范围。

### 25.4 部署环境黑盒验收命令

令牌仅通过环境变量传入，工具不会打印令牌。第二租户令牌可选，传入后会自动验证跨租户读取返回 404。

```bash
ANALYSIS_TOKEN=... ANALYSIS_SECONDARY_TOKEN=... \
python scripts/analysis_acceptance.py load \
  --base-url http://127.0.0.1:8080 \
  --db-id <data-source-id> \
  --question "统计各区域销售额并分析差异" \
  --runs 20 --concurrency 5 --feedback-sla 2 --data-sla 30

ANALYSIS_TOKEN=... \
python scripts/analysis_acceptance.py interrupt \
  --base-url http://127.0.0.1:8080 \
  --db-id <data-source-id> \
  --question "分析近一年销售下降原因"

ANALYSIS_TOKEN=... \
python scripts/analysis_acceptance.py lifecycle \
  --base-url http://127.0.0.1:8080 \
  --db-id <data-source-id> \
  --question "验证创建、发现、重放和中断生命周期"
```
