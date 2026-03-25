# 小蜂助手 核心技术架构与产品文档

## 快速启动 (How to Run)

### 1. 准备工作

请确保您的开发环境中已安装以下基础依赖：

* **Python 3.10+**
* **Node.js 18+**
* (可选) 在 `text2sql-backend` 根目录下创建 `.env` 文件，并填入大模型密钥，格式如下：
  ```
  LLM='[
    {
        "别名":"...",         # 给用户看的名字，如 ChatGPT
        "model_name":"...",   # 调用的模型名，如 gpt-5
        "url":"https://...",  # base_url，需要兼容 OpenAI 的格式
        "api_key":"sk-..."    # API key
    },
    {
        "别名":"...", 
        "model_name":"...", 
        "url":"...",
        "api_key":"..."
    },
    ...
  ]'
  ```
  如果没有在.env中设置大模型密钥，可在系统运行后的弹出窗口中进行设置

### 2. 运行后端服务

打开终端，进入后端目录，安装依赖并启动 FastAPI 服务：

```bash
cd text2sql-backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8080

```

*(注：首次启动时系统会自动下载内置示例数据库并在根目录创建 `data/` 物理隔离仓。)*

### 3. 运行前端应用

打开一个新的终端窗口（保持后端服务在后台运行），进入前端目录，安装依赖并启动开发服务器：

```bash
cd text2sql-frontend
npm install
npm run dev

```

启动完成后，在浏览器中访问控制台输出的本地地址（通常为 `http://localhost:5173` 或 `http://localhost:3000`），即可开始体验。

---

## 一、 核心业务功能 (Core Features)

### 1. 智能数据探索 (Natural Language Data Exploration)

* **对话式分析 (Text-to-SQL)**：用户无需编写 SQL，通过自然语言提问（如“统计上个月各省份的销量排行”），AI 自动理解意图并生成高精度 SQL 并在目标数据库中执行。
* **智能图表生成**：系统根据返回的数据结构，自动选择并渲染最适合的图表类型（包括核心数值指标、数据明细表、柱状图、条形图、饼图等），并支持用户一键无缝切换图表类型。
* **秒级智能推荐 (Dynamic Suggestions)**：打开新对话时，系统基于底层数据库特征，瞬间从预生成的题库中随机召回 4 个高质量的探索问题，打破用户的“冷启动”障碍。
* **自适应 Token 消耗预估仪**：在对话输入框上方实时显示发车 Token 载量，精准感知底层大模型上下文窗口压力，让每一次提问的消耗都透明可控。

### 2. 交互式可视化看板 (Interactive Dashboard)

* **积木式布局**：支持将聊天中的任意图表或数据卡片推送到全局看板，用户可自由拖拽、缩放，构建千人千面的个性化 BI 大屏。
* **双模状态流转**：
  * **实时联动**：看板图表与原对话保持连接，当聊天框中修改提问或更新 SQL 时，看板图表瞬间同步最新数据。
  * **固定快照 (Snapshot)**：一键冻结图表当前状态，不受后续对话修改的影响，完美定格关键业务瞬间。
* **大屏报告导出**：一键将整个排版好的大盘看板渲染为超高清、纯净版的 PDF 数据报告。

### 3. 数据资产管家 (Data Asset Manager)

* **精准靶向同步**：告别传统的“全量拉取”，为管理员提供可视化的资产面板，支持一键识别底层所有的实体表 (Table) 与数据视图 (View)。
* **毫秒级检索**：支持对海量表名及业务注释进行双字段的极速模糊搜索。
* **按需挂载**：管理员可手动勾选核心业务表同步给 AI 大脑，从源头切断系统表或备份表对 AI 的干扰，彻底解决大模型 API 超时与幻觉问题。

### 4. 专家级业务知识库 (RAG Knowledge Base)

* **业务规则与黑话词典 (Documentation)**：允许用户通过自然语言录入极其复杂的业务逻辑或公司内部黑话（如：“高价值客户的定义是……”），AI 在后续生成 SQL 时会自动遵循这些规则。
* **标准 SQL 经验库**：支持手动注入高质量的【提问-SQL】对，作为大模型 Few-Shot 学习的范本。
* **向量级语义检索 (Semantic Search)**：内置纯血的 ChromaDB 向量检索，用户在搜索经验时，无需字面匹配，系统能够理解查询词的语义并精准召回高度相关的底层经验。

### 5. 系统与安全管控 (System & Security)

* **中央控制台 (Central Console)**：超级管理员专属的全局配置中心，一站式管理 AI 基座节点（动态切换模型与修改 Temperature / Context Length 参数）、数据安全防线与角色权限矩阵。
* **全局查询熔断 (Global SQL Interceptor)**：底层物理级安全防线。智能拦截无限制的跨表大查询，强制追加全局阈值上限（如 LIMIT 500），彻底杜绝大模型幻觉拖死底层业务数据库。
* **细粒度权限树 (Dynamic RBAC)**：支持通过前端控制台动态分发底层系统权限（将“连接数据库”与“同步资产”彻底解绑），实现基于角色的 UI 动态渲染。
* **多数据源隔离**：不同用户的聊天记录、收藏的看板完全隔离；并且同一用户在切换不同底层数据库时，其工作区数据也会瞬间随之切换，互不干扰。

---

## 二、 核心技术栈 (Tech Stack)

### 1. 前端技术栈 (Frontend)

* **核心框架**: React 18 (基于 Functional Components 与 React Hooks)
* **UI 组件库**: Ant Design (利用 `Table`, `Modal`, `Tabs`, `Form`, `GridLayout`, `Popover` 等)
* **图表引擎**: ECharts (`echarts-for-react` 封装)
* **可拖拽网格布局**: `react-grid-layout` & `react-resizable`
* **网页截图与 PDF 导出引擎**: `html2canvas` + `jspdf`
* **HTTP 客户端**: `axios`
* **状态与存储管理**: React State (`useState`, `useEffect`) + `localStorage` (本地持久化隔离)

### 2. 后端技术栈 (Backend)

* **核心框架**: FastAPI (Python 异步 Web 框架)
* **请求验证**: Pydantic (`BaseModel`)
* **AI 数据分析框架**: Vanna (处理 Text-to-SQL 管道、数据库连接、RAG 检索)
* **大语言模型对接**: 兼容 OpenAI API 规范的 LLM 接口 (默认支持动态热切换)
* **数据处理**: Pandas (DataFrame 过滤、清洗与转换)

### 3. 数据层与底层存储 (Data & Storage)

* **关系型数据库驱动**: MySQL (`PyMySQL` 等), PostgreSQL (`psycopg2` 等), SQLite (`sqlite3`)
* **向量数据库 (Vector DB)**: ChromaDB (Vanna 底层依赖，采用物理隔离目录 `data/` 存储元数据与向量文件)
* **静态缓存**: 本地 JSON 文件缓存 (用于离线预生成数据的 O(1) 随机召回)

---

## 三、 核心技术实现方案 (Implementation Details)

### 1. RAG 架构下的 Token 探针与高水位线算法
* **剥离 RAG 盲盒机制**：摒弃传统的字符乘法预估模型，采用“基础文本 Token + RAG 知识库盲盒补偿值”的加法模型。
* **自适应高水位线校准**：由于 Vanna 后端检索召回的表结构存在“阅后即焚”特性，前端通过抓取拦截大模型响应中的 `real_usage` 并减去纯文本长度，反向测算出每次隐藏的 RAG 长度。利用 `Math.max(prevOffset, hiddenRagTokens)` 记录当前会话的最大附加载量，确保仪表盘进度稳步攀升，消除 RAG 架构下的视觉恐慌。

### 2. 防 OOM 物理拦截器 (SQL Safety Interceptor)
* **轻量级安全网**：在执行大模型生成的 SQL 之前进行二次安检。利用正则表达式精准识别纯聚合查询（如 COUNT/SUM），并探测是否存在 LIMIT 子句。
* **物理篡改与所见即所得**：对高危查询实施物理级别的强制篡改与截断（强制追加 LIMIT 配置值），并将拦截后的安全 SQL 同步回显至前端代码编辑器。既保证了小白用户的底层数据库安全，又为高级极客保留了手动解除限制的自由度。

### 3. 数据驱动视图的 RBAC 渲染引擎
* **防御“幽灵回滚”与 TDZ 陷阱**：通过精心编排的 React Hooks 声明顺序，确保权限字典 `rbacData` 优先初始化，避免触发 JavaScript 暂时性死区 (Temporal Dead Zone) 导致白屏。
* **动态状态机**：构建基于 `Array.isArray` 与可选链 `?.` 的终极防御状态机，动态计算 `canManageDB`, `canManageAsset` 等功能开关。这套机制直接驱动了顶层导航、侧边栏和下拉菜单的自动挂载与卸载，实现真正意义上的“千人千面”。

### 4. 前端状态流转与联动引擎
* **闭包陷阱 (Stale Closure) 规避**: 在 React 异步状态更新（如 `setCurrentDb`）后需要立刻读取状态时，采用显式参数传递（`overrideDb` 模式）而非依赖外部 State，打破闭包限制。
* **多源数据隔离沙箱**: 利用 `localStorage` 键名拼接策略 (`chatSessions_${username}_${dbName}`)，在纯前端实现了基于用户身份和当前连接数据库的物理级数据隔离，切换数据库时触发 `useEffect` 重新挂载对应沙箱数据。
* **大盘图表状态机 (同步引擎)**:
  * 基于 `useEffect` 深度监听 `[sessions]` 数组变化。
  * 采用 **Snapshot Diffing (快照比对)** 算法：遍历看板 `dashboards` 中的组件，利用 `source.msgId` 溯源匹配。
  * 通过 `isSynced` 布尔值控制数据流：为 `true` 时，接收上游 `sessions` 的 `chartType`, `sql`, `data` 覆写更新；为 `false` 时，执行 `return item` 阻断更新，实现“时间冻结”快照。
  * **级联删除**: 当检测到看板图表的源 `sessionId` 在会话树中已不存在时，触发同步引擎自动清理游离图表实例。

### 5. 动态图表渲染与 DOM 控制
* **ECharts 幽灵状态清除**: 结合 `notMerge={true}` 属性，并在 React 组件层面强行绑定动态 `key={widget.chartType}`，强制 React Virtual DOM 在切换图表类型（如柱状图切饼图）时销毁旧 Canvas 实例并全量重绘，解决跨系列(Series)坐标轴与图形残留问题。
* **高精度 PDF 导出计算**:
  * 利用 `useRef` 获取目标容器的真实 DOM。
  * 调用 `html2canvas` 并设置 `scale: 2` 提升像素采样率以防模糊。
  * 将 Canvas 转为 Base64，结合目标 `jsPDF` 的 A4 尺寸 (`pdfWidth`, `pdfHeight`) 与原图的 Aspect Ratio (宽高比) 进行缩放裁剪计算，最后通过 `pdf.addImage` 写入流。

### 6. Text-to-SQL 数据库解析引擎
* **企业级 DDL 智能抽取**:
  * 摒弃暴力的全量 `SHOW TABLES`，采用查询 `information_schema.tables` 与 `information_schema.columns` 进行精准抽取。
  * 针对不同数据库驱动大小写与列名解析差异，弃用 `row['COLUMN_NAME']`，改用 Pandas DataFrame 的物理位置索引 `row.iloc[n]` 提取元数据。
* **数据库上下文脱钩**: 防止 ORM/连接池上下文污染 `DATABASE()` 函数，在后端全局变量中提取实际 `db_name` 强行注入 SQL 抽取语句中，确保元数据查询的确定性。

### 7. RAG 知识库与离线缓存架构
* **NaN 序列化黑洞处理**: Pandas DataFrame 缺失值默认为 `NaN`，在 FastAPI 返回 JSON 前，强制执行 `df.fillna("")` 数据清洗，防止 JSON 序列化崩溃截断。
* **大模型预生成池化策略**: 在触发库结构同步时，利用 LLM 离线推理高优分析问题，写入本地 `suggestions_cache_{db_name}.json`。
* **O(1) 随机召回**: 前端请求提示建议时，不再穿透调用 LLM，而是利用 Python `random.sample` 进行内存洗牌，实现“零等待”加载体验。

## 四、待持久化数据池 (Pending Persistence)
目前系统状态主要依赖本地存储与内存字典运行，未来向生产环境部署时，需将以下核心数据整体迁移至关系型数据库（如 MySQL/PostgreSQL）：
- 系统用户库及密码哈希映射
- 全局动态设置 (Temperature, Context Length, Global LIMIT)
- RBAC 角色权限树矩阵表
- 底层 AI 大模型基座凭证 (API Keys & Base URLs)
- 用户历史对话记录及看板布局 JSON 树

---

*(本文档记录截至当前的项目开发进度，随着迭代可继续扩充测试和部署方案)*

---