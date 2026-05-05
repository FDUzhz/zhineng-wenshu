# 小蜂助手 (Little Bee Assistant) - 核心技术架构与产品文档

## 快速启动 (How to Run)

### 1. 准备工作

请确保您的开发环境中已安装以下基础依赖：

* **Python 3.10+**
* **Node.js 18+**
* (可选) 在 `text2sql-backend` 根目录下创建 `.env` 文件，并填入大模型密钥，格式如下：
  ```json
  LLM='[
    {
        "别名":"DeepSeek V3",                 // 填写给用户看的别名
        "model_name":"deepseek-chat",   
        "url":"https://api.deepseek.com/v1",  // 强烈建议以 /v1 结尾，确保兼容 OpenAI 官方 SDK 路由
        "api_key":"sk-..."    
    }
  ]'
  ```
  *注：如果没有在 `.env` 中设置，也可在系统首屏的“中央控制台”弹出窗口中进行可视化配置。*

*（可选）如果首次下载 `BAAI/bge-m3` 较慢，可在 `.env` 中配置国内镜像优先：*
```bash
BGE_M3_MIRROR_ENDPOINT=https://hf-mirror.com
BGE_M3_OFFICIAL_ENDPOINT=https://huggingface.co
```
*注：系统会优先使用国内镜像加载向量模型，失败后自动回退官方源。*

### 2. 运行后端服务

打开终端，进入后端目录，安装依赖并启动 FastAPI 服务：

```bash
cd text2sql-backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8080
```

高并发压测或生产建议（多进程 + 线程池 + 缓存命中）：

```bash
cd text2sql-backend
export SQL_EXECUTOR_MAX_WORKERS=24
export SQL_EXACT_CACHE_TTL_SEC=1800
export RAG_SIMILAR_CACHE_TTL_SEC=300
uvicorn main:app --host 0.0.0.0 --port 8080 --workers 4
```

参数说明：
* `SQL_EXECUTOR_MAX_WORKERS`：单进程内 SQL 执行线程池大小。
* `SQL_EXACT_CACHE_TTL_SEC`：完全相同问题对应 SQL 的缓存时长（秒）。
* `RAG_SIMILAR_CACHE_TTL_SEC`：相似问题召回结果缓存时长（秒）。
* `--workers 4`：开启 4 个后端进程，提升多用户并发吞吐能力。

*(注：首次启动时，系统会自动下载内置示例数据库（Chinook），并在根目录创建 `data/` 物理隔离仓用于存储 ChromaDB 向量数据与缓存。)*

### 3. 运行前端应用

打开一个新的终端窗口（保持后端服务在后台运行），进入前端目录，安装依赖并启动开发服务器：

```bash
cd text2sql-frontend
npm install
npm run dev
```

启动完成后，在浏览器中访问控制台输出的本地地址（通常为 `http://localhost:5173`），即可开始体验。

---

## 一、 核心业务功能 (Core Features)

### 1. 智能数据探索 (Natural Language Data Exploration)
* **对话式分析 (Text-to-SQL)**：用户无需编写 SQL，通过自然语言提问，AI 自动理解意图并生成高精度 SQL 并在目标数据库中执行。
* **智能图表与物理探针**：系统不仅能根据数据结构自动渲染柱状、折线、饼图或明细表，还内置了**数值物理探针**，精准识别纯文本明细数据（如邮箱、姓名），强制阻断 AI 乱画图表的幻觉。
* **秒级智能推荐 (Dynamic Suggestions)**：打开新对话时，系统基于底层数据库特征，瞬间从离线预生成的缓存题库中随机召回 4 个高质量的探索问题，打破用户的“冷启动”障碍。
* **自适应 Token 消耗预估仪**：在对话输入框上方实时显示发车 Token 载量，精准感知底层大模型上下文窗口压力，让每一次提问的消耗都透明可控。

### 2. 交互式可视化看板 (Interactive Dashboard)
* **积木式布局**：支持将聊天中的任意图表或数据卡片推送到全局看板，自由拖拽、缩放，构建千人千面的个性化 BI 大屏。
* **双模状态流转**：
  * **实时联动**：看板图表与原对话保持连接，当聊天框中修改提问或更新 SQL 时，看板图表瞬间同步最新数据。
  * **固定快照 (Snapshot)**：一键冻结图表当前状态，不受后续对话修改的影响，完美定格关键业务瞬间。
* **全景无缝 PDF 导出**：引入测算算法，一键生成打破视口限制、无截断、无幽灵高度的超清自适应长图 PDF 报告。

### 3. 数据资产管家 (Data Asset Manager)
* **精准靶向同步**：告别传统的“全量拉取”，为管理员提供可视化的资产面板，支持一键识别底层所有的实体表 (Table) 与数据视图 (View)。
* **毫秒级检索**：支持对海量表名及业务注释进行双字段的极速模糊搜索。
* **按需挂载**：管理员可手动勾选核心业务表同步给 AI 大脑，从源头切断系统表或备份表对 AI 的干扰，彻底解决大模型 API 超时与元数据污染问题。

### 4. 专家级业务知识库 (RAG Knowledge Base)
* **跨轮次业务规则提炼**：大模型具备卓越的上下文指代消解能力，能从多轮对话中自动提炼复杂的业务黑话（如“高消费用户”），并支持将其自动拆分为独立的规则实体入库。
* **伪 SQL 劫持反问**：遇到未定义的业务词汇时，系统会强制阻断 AI 的“预训练脑补”，通过生成伪 SQL 触发拦截器，主动向用户反问口径定义，确保业务严谨性。
* **向量级语义检索 (Semantic Search)**：内置纯血 ChromaDB，无论是表结构还是业务规则，均通过向量匹配召回，实现对模糊自然语言的高效映射。

### 5. 系统与安全管控 (System & Security)
* **八大核心权限矩阵 (Dynamic RBAC)**：细粒度管控 `config_llm` (配置大模型)、`manage_db` (管理数据库)、`view_sql` (查看源码)、`manage_dashboard` (看板管理) 等 8 项核心操作，实现 Admin、Workspace Admin 与普通用户的三级隔离。
* **全局查询熔断 (Global SQL Interceptor)**：底层物理级安全防线。智能拦截无限制的跨表大查询，强制追加全局阈值上限（如 LIMIT 500），并配备 Python 级线程超时硬熔断，彻底杜绝把业务库拖宕机。
* **多数据源隔离沙箱**：不同用户的聊天记录、看板布局完全隔离；同一用户切换不同底层数据库时，其工作区缓存也会瞬间跟随切换，绝不串号。

---

## 二、 核心技术栈 (Tech Stack)

### 1. 前端技术栈 (Frontend)
* **核心框架**: React 18 (基于 Functional Components 与 React Hooks)
* **UI 组件库**: Ant Design (利用受控组件、唯一 Key 消息防抖等高级特性)
* **图表引擎**: ECharts (`echarts-for-react` 封装)
* **可拖拽大屏引擎**: `react-grid-layout` & `react-resizable`
* **高清全景导出引擎**: `html2canvas` + `jspdf`
* **状态管理**: 响应式 React State + 本地 `localStorage` 多重隔离沙箱

### 2. 后端技术栈 (Backend)
* **核心框架**: FastAPI (Python 异步 Web 框架)
* **大语言模型引擎**: 兼容 OpenAI API 规范的通用接入层 (支持 DeepSeek, Qwen, Kimi 等动态热切换)
* **AI 数据分析核心**: Vanna.AI (深度定制：重写 Prompt 中枢、强化 RAG 上下文组装)
* **并发与熔断**: Python `concurrent.futures.ThreadPoolExecutor`
* **数据处理**: Pandas (DataFrame 过滤、清洗与 NaN 序列化修复)

### 3. 数据层与底层存储 (Data & Storage)
* **关系型数据库驱动**: MySQL, PostgreSQL, SQLite
* **向量数据库 (Vector DB)**: ChromaDB (纯本地化部署，数据零外泄)
* **持久化模拟器**: 内存级配置字典 (未来可无缝迁移至 Redis/MySQL) + 本地 JSON 高速缓存。

---

## 三、 核心技术实现方案 (Implementation Details)

### 1. 动态图表渲染与“双写记忆体引擎” (Dual-Write Cache)
* **ECharts 幽灵状态清除**: 结合 `notMerge={true}` 并绑定动态 `key={widget.chartType}`，强制 React Virtual DOM 在切换图表类型时全量重绘，杜绝跨 Series 的坐标轴残留。
* **双写记忆体 (Zoom State Preserver)**：为解决“图表从对话孤立到看板后，拖拽状态重置”的问题，系统在监听 ECharts `datazoom` 事件时，同步将坐标写入“聊天级缓存”和“快照级备份缓存”。即使源对话被物理删除，图表也能无缝切换至备份频道，永远保持用户的最后一次缩放坐标。

### 2. 全景视角 PDF 导出算法 (God-View Export)
* **打破视口截断与 Transform 逃逸**：彻底抛弃传统的 `scrollHeight` 与 A4 比例固定算法。在点击导出的瞬间：
  1. 强行清除容器的 `minHeight` 与外部滚动偏移，执行 `window.scrollTo(0, 0)` 将浏览器视口死死锁定在原点。
  2. 启用**像素雷达扫描** (`getBoundingClientRect`)，遍历所有被 `transform` 绝对定位的图表卡片，精准算出极其极限的最右 (`maxRight`) 和最下 (`maxBottom`) 物理边界。
  3. 按照物理边界撑开绝对无裁切的 DOM，并调用 `html2canvas` 强制执行 `scale: 2` 的超高清采样。
  4. 根据算出宽高比智能适配长卷模式（横向 `l` 或纵向 `p`），生成的 PDF 数据大屏严丝合缝，彻底消除幽灵高度和截断盲区。

### 3. 跨轮次规则提炼与结构化抽取引擎 (Structured RAG Extraction)
* **根治“信息密度偏见”与“合并惯性”**：传统的 RAG 抽取容易丢失多轮对话中的指代信息，或将不同的概念揉成一段话。
* 系统利用 `[{role}]` 角色标识强化历史对话边界，并通过 Prompt 强制大模型进行跨轮次推理，最后利用正则表达式 `re.search(r'\[.*\]')` 捕获大模型输出的严谨 **JSON 数组**。
* 后端通过遍历数组，将“高销月”和“低销月”等规则**拆分为独立的 Document 循环写入 ChromaDB**，大幅度提高未来 SQL 检索阶段的向量命中精度。

### 4. 多模态认知防线：物理探针与伪 SQL 劫持
* **数值物理探针 (Numeric Physical Probe)**：大模型看到 JSON 就有画图的冲动。系统在 Python 引擎侧前置拦截，遍历第一行数据判断是否存在 `int/float` 类型的字段 (`has_numeric`)。如果查出的全是邮箱或姓名，将强制向 LLM 下发【一票否决】指令，死死将渲染模式锁定为 `table`。
* **伪 SQL 劫持反脑补 (Pseudo-SQL Hijack)**：当用户提问包含未定义的业务词汇时，大模型往往会滥用预训练知识“瞎编”口径。系统在 Vanna 的 Prompt 中植入最高行为指令：遇到未知词汇，必须停止生成有效查询，并输出形如 `SELECT 'CLARIFY: 什么是XXX'` 的**合法伪 SQL**。后端捕获该特征后，瞬间转换为友好的 UI 反问，彻底堵死大模型幻觉。

### 5. 防 OOM 物理拦截与线程级熔断 (SQL Safety Interceptor)
* **SQL 语法级拦截**：利用正则表达式精准识别纯聚合查询（如 COUNT/SUM，直接放行），对常规的 SELECT 实施物理级别的强制篡改与截断（自动追加 `LIMIT 500` 配置值）。
* **线程池硬熔断**：将数据库 `run_sql` 放入 `ThreadPoolExecutor` 隔离运行。结合用户设置的 Timeout 阈值，一旦查询超时立刻引发 `TimeoutError` 并强制关闭线程池（拔网线），并将优化建议（如增加时间范围条件）反馈给用户，彻底保护底层数据库免受“大表全表扫描”的毁灭性打击。

### 6. RAG 架构下的 Token 探针与高水位线算法
* **剥离 RAG 盲盒机制**：摒弃传统的字符乘法预估模型。通过抓取大模型响应报文中的 `real_usage.prompt_tokens` 真实消耗，反向测算出每次隐藏的向量知识库（RAG）附加长度。
* **自适应高水位线校准**：利用 `Math.max(prevOffset, hiddenRagTokens)` 算法记录当前会话的最大附加载量，确保仪表盘的 Token 百分比进度稳步攀升，消除 RAG 黑盒带来的视觉恐慌。

## 四、待持久化数据池 (Pending Persistence)
目前系统状态主要依赖本地存储 (localStorage) 与后端内存字典 (Memory Dict) 运行以保证极速的开发测试体验。未来向生产环境部署时，需将以下核心数据迁移至关系型数据库（如 PostgreSQL/MySQL）：
- 系统用户账号表及权限树映射 (Role-Based Policies)
- 全局动态设置 (Temperature, Context Length, Timeout)
- 底层 AI 大模型基座凭证 (API Keys, Base URLs 及 Default 路由)
- 用户历史对话 JSON 树及仪表盘布局 (Dashboard Layouts) 状态表

---

*(本文档记录截至当前架构重构版本。随着后续迭代，可继续扩充分布式部署与生产级网关方案)*