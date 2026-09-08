# 小蜂助手 (Little Bee Assistant) - 核心技术与产品文档

## 快速启动

### 1. 环境准备

- **Python 3.10+**
- **Node.js 18+**

可选：在 `text2sql-backend` 目录下创建 `.env` 文件配置大模型：

```json
LLM='[
  {
      "id": "deepseek_v3",
      "name": "DeepSeek V3",
      "model": "deepseek-chat",
      "base_url": "https://api.deepseek.com/v1",
      "api_key": "sk-..."
  }
]'
```

也可以在首屏的"中央控制台"可视化配置。如需加速首次向量模型下载：

```bash
BGE_M3_MIRROR_ENDPOINT=https://hf-mirror.com
BGE_M3_OFFICIAL_ENDPOINT=https://huggingface.co
```

### 2. 启动后端

```bash
cd text2sql-backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8080
```

生产部署建议：

```bash
export SQL_EXECUTOR_MAX_WORKERS=24
export SOURCE_PREVIEW_MAX_WORKERS=3
export SQL_EXACT_CACHE_TTL_SEC=1800
export RAG_SIMILAR_CACHE_TTL_SEC=300
uvicorn main:app --host 0.0.0.0 --port 8080 --workers 4
```

| 环境变量 | 说明 |
|---|---|
| `SQL_EXECUTOR_MAX_WORKERS` | 单进程 SQL 执行线程池大小 |
| `SOURCE_PREVIEW_MAX_WORKERS` | 来源预览独立线程池大小，同时也是 SQL 生成前的最大预览来源数 |
| `SQL_EXACT_CACHE_TTL_SEC` | 相同问题 SQL 缓存时长（秒） |
| `RAG_SIMILAR_CACHE_TTL_SEC` | 相似问题召回结果缓存时长（秒） |
| `LOG_LEVEL` | 后端日志级别，默认 `INFO` |
| `LOG_FILE` | 滚动日志路径，默认为仓库根目录的 `backend.log`；空字符串可禁用文件日志 |
| `LOG_MAX_BYTES` | 单个日志文件最大字节数，默认 20 MiB |
| `LOG_BACKUP_COUNT` | 滚动历史日志保留数，默认 5 |

### 3. 启动前端

```bash
cd text2sql-frontend
npm install
npm run dev
```

浏览器访问 `http://localhost:5173` 开始体验。

---

## 一、核心业务功能

### 1. 智能数据探索 (Natural Language Data Exploration)

- **对话式分析 (Text-to-SQL)**：用户无需编写 SQL，通过自然语言提问，AI 自动理解意图、检索相关表结构和业务规则，生成高精度 SQL 并在目标数据库中执行。
- **简单 + 复杂双模式管线**：
  - 简单模式：SQL 生成与有限轮纠错 → 语法审查 → 安全校验 → 隔离注入 → 执行 → 图表推荐，全程 SSE 流式推送进度。
  - 复杂模式：六阶段任务管线（规划 → 拆解 → 调度 → 执行 → 验证 → 汇总），自动将多指标、多维度问题拆解为拓扑排序后的子任务并行执行；当前汇总阶段聚合子任务结果与思考过程，详细业务报告需由用户继续触发“AI 深度分析”。
- **数据来源治理**：RAG 召回候选表后，先按问题语义精选并收窄 SQL Prompt 中的 DDL，再生成 SQL；来源卡片展示和脱敏样本预览与 SQL 管线并行。最终已确认来源以通过校验的 SQL 实际引用表为准，候选中未使用的表会被移除。
- **业务语义卡片**：数据资产管家可基于表结构和业务知识自动生成表级语义卡片，并维护业务名、数据粒度、别名、适用/不适用问题、指标、维度和关联。卡片会写入 DDL 向量文档，也可在「业务知识库与术语字典 → 表结构记忆」中查看。
- **多指标召回**：对“入库、出库、调拨、退货”等并列业务项，保留完整问题并生成各业务项的聚焦查询，多路向量召回后融合排序，降低长问题语义稀释造成的漏表。
- **表召回评测**：可对 JSON/JSONL 标注集或现有评测 CSV 计算 Recall@K、Precision@K 和整题完整召回率：`python text2sql-backend/scripts/evaluate_table_retrieval.py <评测文件> --ks 1,3,5,8`。
- **全链路过程透明**：处理全程向用户推送“证据式”详细过程而非概述——召回的具体业务规则名、相关表名、候选来源清单与精选交集、相似 SQL 经验、每轮 SQL 校验的失败原因与耗时；每次交付附带“数据凭证”（返回行数 / 截断状态 / 查询耗时 / 确认来源），并支持对单条历史结果继续提问。
- **派生计算**：复杂管线支持无 SQL 的纯计算子任务（如占比 ratio、增长率 growth_rate、差值 difference），直接基于上游子任务数值结果运算。
- **思考过程展示**：Prompt 要求模型用 `<think>` 标签返回“业务意图 → 取数步骤 → 技术映射”三段式说明；模型未按格式返回或命中 SQL 缓存时，系统使用可用内容或缓存提示作为降级展示。
- **智能图表与物理探针**：根据数据结构自动渲染柱状图、折线图、饼图或明细表，内置数值物理探针识别纯文本数据（如邮箱、姓名），强制阻断无意义的图表渲染。
- **动态推荐问题**：新对话基于底层数据库特征，从 LLM 生成的缓存题库中随机抽取 4 个高质量探索问题，支持"换一批"即时重生成。出题过程强制信息安全红线：提示词禁止输出物理表名/字段名（一律译为业务口语），并在生成后用确定性过滤器兜底，任何标题或描述中出现库表结构标识的问题都会被丢弃，不外泄数据模型。
- **自适应 Token 消耗预估**：在输入框上方实时显示预估 Token 开销，基于真实 API 响应的 `prompt_tokens` 反向测算 RAG 隐藏载量。

### 2. 交互式可视化看板 (Interactive Dashboard)

- **积木式布局**：将聊天中的任意图表或数据卡片推送到全局看板，支持自由拖拽、缩放。
- **双模状态**：实时联动（看板同步对话修改）与固定快照（一键冻结当前状态）。
- **全景 PDF 导出**：基于像素雷达扫描算法的超清自适应长图 PDF 报告，消除视口截断和幽灵高度。

### 3. 数据资产管家 (Data Asset Manager)

- **多数据源支持**：MySQL、PostgreSQL、ClickHouse、SQL Server、SQLite（本地文件 / Chinook 示例）、CSV 导入。
- **精准靶向同步**：可视化资产面板，支持按需勾选核心业务表同步给 AI，从源头过滤系统表、备份表。
- **毫秒级检索**：对表名和业务注释进行双字段模糊搜索。

### 4. 专家级业务知识库 (RAG Knowledge Base)

- **混合检索 (Hybrid Retrieval)**：合并 ChromaDB 向量召回与已训练 DDL/业务规则的关键词打分、重排序结果。`doc/` 目录中的资料需先导入知识库，主查询不会直接扫描该目录。
- **来源精选 (LLM Filtering)**：RAG 召回的是候选全量，真正进入取数来源还需 LLM 依据问题语义与字段结构做精选，且只能从候选内选择——与 SQL 实际引用共同构成“RAG 召回 ∩ LLM 精选 ∩ SQL 实际使用”的三重交集。
- **跨轮次规则提炼**：LLM 从多轮对话中自动提炼业务术语定义，拆分为独立规则实体写入向量库。
- **伪 SQL 劫持反问**：遇到未定义业务词汇时，LLM 生成 `CLARIFY:` 伪 SQL，后端捕获后转为 UI 反问，阻断预训练幻觉。
- **知识库校验**：管理员可手动触发 LLM 校验业务规则或标准 SQL 与当前 DDL、数据库方言之间的歧义、缺表缺字段和语法冲突；该校验是独立治理功能，不是每次问数请求的自动前置步骤。

### 5. 系统安全与多租户管控

- **角色与功能权限**：platform_admin 使用独立平台管理接口；租户工作区在前端按 admin / workspace_admin / user 的权限配置控制数据源、知识库、LLM、SQL 查看与编辑等入口。当前部分租户管理 API 仍只校验登录态，生产部署前需补充后端权限依赖，不能只依赖前端隐藏按钮。
- **AST 级租户隔离**：SQL 生成管线基于 sqlglot 遍历 SELECT 查询块，并依据已召回 DDL 中带 `CustomerId` 的表追加租户条件。直接 SQL 接口也包含 AST 兜底，但当前已有条件识别和 JOIN 注入语义仍需继续加固。
- **全局查询熔断**：智能拦截无 LIMIT 的大查询，强制追加全局上限（默认 LIMIT 500），ClickHouse 自动识别 SETTINGS/FORMAT 子句位置正确插入。
- **查询超时与取消**：SQL 在 ThreadPoolExecutor 中执行；超时后取消尚未开始的 Future，并通过查询 ID/连接句柄请求数据库驱动终止正在执行的查询。SQLite 使用 `interrupt()`，PostgreSQL 使用 `cancel()`，ClickHouse 使用 `KILL QUERY`，MySQL/SQL Server 关闭或取消当前查询连接。
- **多数据源隔离沙箱**：不同用户、不同数据源的对话记录和看板布局完全隔离。
- **安全关键字拦截**：阻止 UPDATE / DELETE / DROP / ALTER 等写操作 SQL 执行。

---

## 二、核心技术栈

### 前端

| 类别 | 技术 |
|---|---|
| 核心框架 | React 19 (Functional Components + Hooks) |
| UI 组件库 | Ant Design 6 |
| 图表引擎 | ECharts 6 (echarts-for-react) |
| 拖拽大屏 | react-grid-layout + react-resizable |
| Markdown 渲染 | react-markdown |
| PDF 导出 | html2canvas + jspdf |
| HTTP 客户端 | axios |
| 构建工具 | Vite 8 |

### 后端

| 类别 | 技术 |
|---|---|
| 核心框架 | FastAPI (Python 异步 Web) |
| LLM 接入层 | 兼容 OpenAI API 规范（支持 DeepSeek、Qwen、Kimi 等动态热切换） |
| AI 核心 | 深度定制 Vanna.AI（Prompt 中枢重写、RAG 上下文组装增强） |
| SQL 解析 | sqlglot（AST 语法树解析、租户隔离注入、方言转换） |
| 向量数据库 | ChromaDB（纯本地部署，嵌入模型 BGE-M3） |
| 并发与熔断 | concurrent.futures.ThreadPoolExecutor |
| 数据处理 | Pandas |
| Token 计量 | tiktoken |
| 数据库驱动 | clickhouse-connect、pymssql、SQLAlchemy、sqlite3 |

### 数据层

| 类别 | 技术 |
|---|---|
| 关系型数据库 | MySQL、PostgreSQL、ClickHouse、SQL Server、SQLite |
| 向量数据库 | ChromaDB（纯本地化） |
| 缓存 | JSON 文件缓存 + 内存级配置字典 |
| 审计日志 | SQLite（qa_audit_log.db） |

---

## 三、系统架构

### 后端模块结构

```
text2sql-backend/
├── main.py                    # FastAPI 应用入口、中间件、路由注册
├── core/
│   ├── vanna_custom.py        # 深度定制 Vanna 基类（Prompt 中枢、SQL 安全、AST 隔离）
│   ├── config.py              # 全局配置与默认值
│   ├── state.py               # 全局应用状态（租户 VN 实例、活跃数据源）
│   ├── security.py            # JWT 鉴权、Bearer Token 提取
│   ├── models.py              # SQLAlchemy ORM 模型
│   ├── db.py                  # 数据库连接与 Session 管理
│   ├── logging.py             # 统一日志
│   ├── metrics.py             # 系统指标监控端点
│   ├── rate_limit.py          # 请求频率限制
│   ├── error_handler.py       # 全局异常处理
│   ├── exceptions.py          # 自定义异常
│   └── settings.py            # 动态配置管理
├── routers/
│   ├── chat.py                # 核心对话端点（/api/ask、简单+复杂管线、SQL 生成管线）
│   ├── complex_engine.py      # 复杂问题任务拆解与并行执行管线（6 阶段）
│   ├── database.py            # 数据源管理、表结构训练、系统设置
│   ├── auth.py                # 用户认证、租户与用户角色管理
│   ├── knowledge.py           # 知识库管理（规则/问答对/表结构训练）
│   └── sessions.py            # 会话与仪表板云同步
├── services/
│   ├── rag_retriever.py       # RAG 混合检索（向量+训练语料关键词）、相似 SQL 过滤
│   ├── ddl_utils.py           # 解析器安全的 DDL 渲染与旧式注释修复
│   ├── analysis/              # 分析引擎（来源发现/LLM 精选/结果处理/自适应补充/工单与留存）
│   │   ├── source_discovery.py  # 从 DDL 发现业务来源候选
│   │   ├── source_selection.py  # LLM 精选 RAG 候选（RAG ∩ LLM 交集）
│   │   ├── result_processing.py # 结果字段清洗/派生与空结果降级
│   │   └── adaptive_loop.py     # 首批数据后的确定性补充分析决策
│   ├── sql_execution.py       # SQL 超时等待、查询级取消与连接取消注册
│   ├── context_gate.py        # 对话上下文依赖判断（规则+LLM 分类）
│   └── query_context.py       # 检索上下文与 Trace 数据模型
├── schemas/
│   └── payloads.py            # Pydantic 请求/响应模型
├── migrations/                # 数据库迁移脚本
├── tests/                     # pytest 测试套件
└── data/                      # 运行时数据（ChromaDB、缓存、审计日志）
```

### 请求处理管线

```
用户提问 → Context Gate(历史依赖判断, 继承/覆盖业务上下文)
  → RAG 混合检索(向量召回 + 已训练语料关键词重排, 召回业务规则/相关表结构/相似 SQL 经验)
    → DDL 质量闸门(无 DDL 直接熔断，避免猜表猜字段)
      → LLM 来源精选 ══╗  并行：与 SQL 生成同时进行，不阻塞主线程
      → [简单] SQL 生成管线 ═╝ / [复杂] 任务拆解与并行执行管线
        → 两路结果汇合：SQL 实际取数来源 ∩ LLM 精选(即 RAG ∩ LLM ∩ SQL 三重交集)
          → 伪 SQL/来源预览/数据交付并行推送
            → AST 租户隔离注入
              → 安全关键字拦截
                → SQL 执行(线程池 + 超时取消)
                  → 图表渲染建议 + 数据凭证(行数/截断/耗时/确认来源)
                    → 审计日志记录
```

### SQL 生成管线

```
LLM 调用 → <think> 思考提取 → SQL 代码块提取
  → 伪 SQL 检测(CLARIFY/CHAT/ERROR)
    → 格式校验(SELECT/WITH 开头)
      → LLM 语法审查 + sqlglot 解析验证
        → 安全关键字检查
          → 规则表名强校验
            → AST 租户隔离注入
              → ClickHouse SQL 预修正(IFNULL→ifNull、SETTINGS 追加)
                → LIMIT 强制追加
                  → 执行(超时取消)
```

### 复杂查询管线

```
规划(Plan) → 拆解(Decompose) → 调度(Dispatch)
  → 批次执行(Execute)
    → SQL 子任务: 复用 SQL 生成管线
    → 派生子任务: 基于上游结果数值计算(ratio/growth/difference)
      → 验证(Verify): 记录子任务失败信息
        → 汇总(Summarize): 聚合子任务结果与思考过程
```

---

## 四、核心技术实现

### 1. AST 级租户隔离

基于 sqlglot 将 SQL 解析为语法树，遍历所有 SELECT 查询块（含子查询），按表级精准注入 `CustomerId = 'tenant_id'` 条件。

处理流程：
1. 从 Prompt/DDL 中识别包含 `CustomerId` 的物理表（`extract_tables_with_column_from_ddl`）
2. 遍历 AST 找到每个 SELECT 直接引用的 FROM/JOIN 物理表
3. 仅对含隔离列的表追加 `alias.CustomerId = 'value'`
4. 将隔离条件追加到命中表所在的 SELECT 查询块
5. 解析失败时触发物理拦截，返回错误而非执行未修复的 SQL

当前限制：已有条件的重复识别只覆盖部分 EQ 场景，IN 条件和外连接右表的注入位置仍需继续加固；直接 SQL 接口也不应被视为完整的数据库代理安全边界。

### 2. ClickHouse 方言兼容

LLM 默认偏向 MySQL 语法。系统通过三层机制保障 ClickHouse 兼容：

- **Prompt 规则**：10 条专项语法红线，覆盖 9 类函数映射（`IFNULL`→`ifNull`、`DATE_SUB`→`subtractDays`、`GROUP_CONCAT`→`groupArray`/`arrayStringConcat`、`CAST`→`toInt64`/`toString` 等）、JOIN SETTINGS、大小写敏感、列别名限制、GROUP BY 严格模式。
- **预执行修正**：`fix_clickhouse_sql()` 在 SQL 执行前自动替换 `IFNULL`→`ifNull`，并为含 JOIN 的查询自动追加 `SETTINGS distributed_product_mode = 'allow'`。
- **错误诊断增强**：执行失败时根据错误消息关键词附加 ClickHouse 专项修复提示，帮助 LLM 在重试轮中自我纠正。

### 3. RAG 混合检索与知识库校验

查询阶段使用两路检索：

1. **向量检索**：ChromaDB 语义相似度召回 DDL 和业务规则
2. **关键词检索**：对向量库中已训练的完整 DDL、业务规则和 SQL 经验语料进行中英文关键词打分、补充召回与重排序

`doc/` 下的 Markdown 不会被查询链路直接扫描，需要通过训练接口导入后才能参与召回。知识库页面另提供管理员手动校验能力，对规则或标准 SQL 做歧义、缺表缺字段和方言冲突检查，并保存校验记录。

### 4. 对话上下文依赖判断 (Context Gate)

避免将无关历史对话噪声注入 prompt。通过两层判断：
1. **快速规则**：检测指代词（"这个"、"那一类"、"上面的"等 12 个标记）
2. **LLM 分类**：规则未命中时用轻量 LLM 调用判断问题是否需要历史上下文补全

### 5. 伪 SQL 劫持反幻觉

当用户使用未定义的业务术语时，Prompt 指示 LLM 生成 `CLARIFY:` 或 `CHAT:` 伪 SQL。后端捕获后：
- 返回 `is_pseudo_sql: true` 和澄清消息
- 前端渲染为友好的反问 UI，而非尝试执行无效 SQL
- 避免 LLM 使用预训练知识"脑补"未定义的业务口径

### 6. 防 OOM 行数限制与查询超时取消

- **SQL 语法级**：识别纯聚合查询（COUNT/SUM 无 GROUP BY）直接放行，其余 SELECT 强制追加 LIMIT
- **线程池隔离**：`run_sql` 放入 ThreadPoolExecutor，避免阻塞 FastAPI 事件循环
- **查询级取消**：为每次执行分配独立查询 ID；超时后先取消排队 Future，再调用当前数据库驱动对应的取消动作，避免超时查询继续长期占用工作线程和数据库资源
- ClickHouse 场景特殊处理：LIMIT 插入在 SETTINGS/FORMAT 子句之前，符合 ClickHouse 语法顺序

### 7. Token 探针与自适应负载估算

- 从 LLM 响应 `usage.prompt_tokens` 真实消耗反向测算 RAG 附加载量
- 用 `Math.max(prevOffset, hiddenRagTokens)` 高水位线算法记录会话最大附加量
- 消除 RAG 黑盒带来的 Token 预估偏差

### 8. 双写记忆体引擎 (Dashboard Zoom Preserver)

图表从对话孤立到看板后拖拽状态重置的问题，通过"聊天级缓存"和"快照级备份缓存"双通道写入解决。监听 ECharts `datazoom` 事件时同步写入两个缓存通道，即使源对话被物理删除，图表也能从备份通道恢复最后一次缩放坐标。

---

## 五、数据持久化与扩展方向

当前系统状态主要依赖后端内存字典 + 本地 JSON 文件 + SQLite 审计日志。向生产环境部署时建议迁移：

- 系统用户账号表及权限树映射
- 全局动态设置 (Temperature、Context Length、Timeout)
- LLM 基座凭证 (API Keys、Base URLs)
- 对话历史与仪表板布局
- 会话同步与云备份

---

*(本文档记录截至当前架构版本。随后续迭代持续更新。)*
