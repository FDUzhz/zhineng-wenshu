"""
自定义 Vanna 模块。

扩展 Vanna 的 OpenAI_Chat + ChromaDB_VectorStore，提供：
- BAAI/bge-m3 本地向量模型的全局预加载（支持镜像回退）
- 多租户 ChromaDB 路径隔离和兼容性处理
- 数据隔离感知的 SQL 生成 prompt 构建
- 增强的 SQL 安全校验
"""

import os
# 在导入 huggingface 相关库之前设置 HF_ENDPOINT 镜像，加速国内模型下载
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
import json
import re
import sqlite3
from vanna.openai import OpenAI_Chat
from vanna.chromadb import ChromaDB_VectorStore
from chromadb.utils import embedding_functions

from core.settings import get_settings
from core.logging import get_logger

logger = get_logger()


class DisabledBgeEmbeddingFunction:
    """
    Placeholder embedding function used when BGE-M3 is unavailable at startup.

    It lets FastAPI boot in offline environments while failing clearly if a
    vector-store operation is attempted before the model cache is prepared.
    """

    def __init__(self, reason: str):
        self.reason = reason

    @staticmethod
    def name():
        return "sentence_transformer"

    def __call__(self, input):
        raise RuntimeError(
            "BAAI/bge-m3 向量模型未加载，当前无法执行知识库向量检索或训练。"
            "请联网预下载模型，或设置 BGE_M3_ALLOW_NETWORK_ON_STARTUP=true 后重启。"
            f" 原始错误: {self.reason}"
        )


def _with_temp_env(overrides: dict[str, str | None], func):
    original = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return func()
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def normalize_customer_id(customer_id):
    """
    规范化客户 ID。

    兼容历史数据中的 "cust_xxx" 前缀格式，统一去除前缀后返回纯 ID。
    用于数据隔离时与数据库中的 CustomerId 字段值进行匹配。

    Args:
        customer_id: 原始客户 ID，可能为 None 或带 "cust_" 前缀

    Returns:
        规范化后的纯数字/字符串 ID，或 None
    """
    if customer_id is None:
        return None
    raw = str(customer_id).strip()
    if not raw:
        return None
    if raw.lower().startswith("cust_") and len(raw) > 5:
        return raw[5:]
    return raw


def _preload_global_bge_embedding():
    """
    全局预加载 BAAI/bge-m3 向量模型。

    加载策略：
    1. 优先只从本地缓存加载，避免离线环境启动失败
    2. 设置 BGE_M3_ALLOW_NETWORK_ON_STARTUP=true 时，再尝试镜像/官方源
    3. 所有方式失败时返回禁用占位函数，后台仍可启动

    BGE-M3 是 BAAI 的多语言 embedding 模型，支持中英文混合检索，
    生成 1024 维向量，用于 RAG 阶段的语义相似度匹配。

    Returns:
        SentenceTransformerEmbeddingFunction: 全局共用的 embedding 函数实例
    """
    logger.info("正在全局预加载 BAAI/bge-m3 向量模型到内存...")

    settings = get_settings()
    last_error = None

    try:
        global_ef = _with_temp_env(
            {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            },
            lambda: embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="BAAI/bge-m3",
                local_files_only=True,
            ),
        )
        logger.info("全局向量模型已从本地缓存加载")
        return global_ef
    except Exception as e:
        last_error = e
        logger.warning("本地缓存中未能加载 BGE 模型", error=str(e))

    if not settings.bge_m3_allow_network_on_startup:
        logger.warning(
            "BGE 模型未加载，后台将继续启动；知识库向量检索/训练会暂不可用",
            error=str(last_error),
        )
        return DisabledBgeEmbeddingFunction(str(last_error))

    mirror_endpoint = settings.bge_m3_mirror_endpoint.strip()
    official_endpoint = os.getenv("BGE_M3_OFFICIAL_ENDPOINT", "https://huggingface.co").strip()
    endpoint_candidates = []

    if mirror_endpoint:
        endpoint_candidates.append(("国内镜像", mirror_endpoint))
    if official_endpoint and official_endpoint != mirror_endpoint:
        endpoint_candidates.append(("官方源", official_endpoint))
    if not endpoint_candidates:
        endpoint_candidates.append(("默认源", ""))

    # 保存原始 HF_ENDPOINT 以便失败后恢复
    original_hf_endpoint = os.environ.get("HF_ENDPOINT")
    for source_name, endpoint in endpoint_candidates:
        try:
            if endpoint:
                os.environ["HF_ENDPOINT"] = endpoint
                logger.info("尝试加载 BGE 模型", source=source_name, endpoint=endpoint)
            else:
                os.environ.pop("HF_ENDPOINT", None)
                logger.info("尝试从默认源加载 BGE 模型")

            global_ef = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="BAAI/bge-m3"
            )
            logger.info("全局向量模型加载完毕", source=source_name)
            return global_ef
        except Exception as e:
            last_error = e
            logger.warning("BGE 模型加载失败，尝试下一个源", source=source_name, error=str(e))

    # 所有源均失败，恢复原始 HF_ENDPOINT 并抛出异常
    if original_hf_endpoint:
        os.environ["HF_ENDPOINT"] = original_hf_endpoint
    else:
        os.environ.pop("HF_ENDPOINT", None)

    logger.warning(
        "BGE 模型联网加载失败，后台将继续启动；知识库向量检索/训练会暂不可用",
        error=str(last_error),
    )
    return DisabledBgeEmbeddingFunction(str(last_error))


# 模块加载时立即预加载 BGE 模型，确保后续所有 ChromaDB 操作使用一致的 embedding
GLOBAL_BGE_EF = _preload_global_bge_embedding()


def _collect_embedding_names(node, names):
    """
    递归遍历 ChromaDB 集合的 JSON schema 树，
    从中提取所有 embedding function 的名称。
    """
    if isinstance(node, dict):
        if node.get("embedding_function", {}).get("name"):
            names.add(node["embedding_function"]["name"])
        for value in node.values():
            _collect_embedding_names(value, names)
    elif isinstance(node, list):
        for item in node:
            _collect_embedding_names(item, names)


def _persisted_embedding_names(path):
    """
    读取 ChromaDB 持久化存储中已有的 embedding function 名称集合。

    直接查询 chroma.sqlite3 的 collections 表，解析 schema JSON，
    用于检测已有向量库的 embedding 是否与 BGE-M3 兼容。

    Args:
        path: ChromaDB 持久化目录路径

    Returns:
        set: 已有集合使用的 embedding function 名称集合
    """
    chroma_db = os.path.join(path, "chroma.sqlite3")
    if not os.path.exists(chroma_db):
        return set()

    names = set()
    try:
        conn = sqlite3.connect(chroma_db)
        try:
            rows = conn.execute(
                "SELECT schema_str FROM collections WHERE schema_str IS NOT NULL"
            ).fetchall()
        finally:
            conn.close()

        for (schema_str,) in rows:
            if not schema_str:
                continue
            try:
                _collect_embedding_names(json.loads(schema_str), names)
            except json.JSONDecodeError:
                # 兼容非标准 JSON：用子串匹配识别常见的 embedding 名称
                if '"name":"default"' in schema_str:
                    names.add("default")
                if '"name":"sentence_transformer"' in schema_str:
                    names.add("sentence_transformer")
    except Exception as e:
        print(f"读取 Chroma 向量库配置失败，将交由 Chroma 初始化处理: {e}")

    return names


def _resolve_bge_vector_path(config):
    """
    解决 ChromaDB 向量库的 embedding 兼容性问题。

    如果持久化的向量库使用了与 BGE-M3 不兼容的 embedding function，
    则自动切换到新的子目录（原路径 + "_bge_m3"），避免向量维度冲突。

    Args:
        config: ChromaDB 配置字典，含 path 字段

    Returns:
        可能修改了 path 的配置字典
    """
    if config.get("client", "persistent") != "persistent":
        return config

    path = config.get("path")
    if not path:
        return config

    persisted_embeddings = _persisted_embedding_names(path)
    incompatible_embeddings = persisted_embeddings - {"sentence_transformer"}
    if incompatible_embeddings:
        bge_path = f"{path}_bge_m3"
        print(
            "检测到历史 Chroma 向量库使用的 embedding 与 BAAI/bge-m3 不兼容 "
            f"({', '.join(sorted(incompatible_embeddings))})，已切换到新的向量目录: {bge_path}"
        )
        config["path"] = bge_path

    return config


class CustomizedVanna(ChromaDB_VectorStore, OpenAI_Chat):
    """
    定制的 Vanna 引擎。

    多继承 ChromaDB_VectorStore（向量检索）和 OpenAI_Chat（LLM 调用），
    整合 BGE-M3 向量化、数据隔离 prompt 生成、SQL 安全校验等功能。
    """

    def __init__(self, client=None, config=None):
        if config is None:
            config = {}

        # 使用全局预加载的 BGE-M3 embedding function
        config['embedding_function'] = GLOBAL_BGE_EF
        # 解决历史向量库的 embedding 兼容性问题
        config = _resolve_bge_vector_path(config)

        # 按 MRO 顺序初始化两个父类
        ChromaDB_VectorStore.__init__(self, config=config)
        OpenAI_Chat.__init__(self, client=client, config=config)

        self.dialect = config.get('dialect', 'mysql')
        self.isolation_customer_id = normalize_customer_id(config.get('isolation_customer_id', None))
        self.isolation_field_name = config.get('isolation_field_name', 'CustomerId')

    def generate_prompt(self, question, ddl, documentation=None, examples=None):
        """
        构建生成 SQL 的系统 prompt。

        整合表结构(DDL)、业务规则(documentation)、Few-Shot 示例(examples)
        和数据隔离约束，构建结构化的 natural-language-to-SQL prompt。

        Args:
            question: 用户的自然语言问题
            ddl: 相关表的 DDL 语句
            documentation: 匹配到的业务规则文档（可选）
            examples: 相似历史 SQL 示例（可选）

        Returns:
            str: 完整的 LLM prompt 字符串
        """
        prompt = f"You are a {self.dialect} expert. Translate natural language into executable {self.dialect} SQL queries.\n\nSchema:\n{ddl}\n"

        if documentation:
            prompt += f"\nBusiness Rules & Documentation (VERY IMPORTANT):\n{documentation}\n"

        if examples:
            prompt += f"\nExamples:\n{examples}\n"

        prompt += "\n=== RESPONSE GUIDELINES ===\n"
        prompt += "- When calculating SUM, COUNT, etc. for a specific entity, ALWAYS include the entity's name in the SELECT clause.\n"
        prompt += "- AMBIGUITY CHECK: If a search term could refer to multiple different tables or columns, output EXACTLY: `CLARIFY: 您是指名为...的艺人，还是专辑/曲目？`\n"
        prompt += "- DO NOT ask for definitions of UI terms like '图表' (chart), '柱状图' (bar chart), '折线图' (line chart).\n"
        prompt += "- ONLY generate a valid SELECT statement or a CLARIFY statement.\n"

        if self.dialect and "clickhouse" in self.dialect.lower():
            prompt += (
                "\n=== 【ClickHouse 时间范围规范 - 强制执行】===\n"
                "禁止硬编码任何年份或月份字符串，必须用函数动态计算。\n"
                "禁止用 subtractYears 做月份级范围，统一转换为 subtractMonths。\n"
                "\n"
                "  本月（查单个完整月时，需同时写上下界）:\n"
                "    field >= toStartOfMonth(now()) AND field < toStartOfMonth(addMonths(now(), 1))\n"
                "\n"
                "  近 N 个月趋势/历史（只需下界，上界留给 ClickHouse 自然截止到当前）:\n"
                "    field >= toStartOfMonth(subtractMonths(now(), N))\n"
                "\n"
                "  近 N 年（等价转换为月数）:\n"
                "    field >= toStartOfMonth(subtractMonths(now(), N*12))\n"
                "\n"
                "  近 N 天（日级精度）:\n"
                "    field >= subtractDays(today(), N)\n"
                "\n"
                "  要结合表的 日期 字段格式进行处理：对于字符串 'YYYYMM' 格式（形如 '202506'）:\n"
                "    当前月: YeahMonth = formatDateTime(now(), '%Y%m')\n"
                "    近 N 个月: YeahMonth >= formatDateTime(subtractMonths(now(), N), '%Y%m')\n"
                "    严禁写成字面量如 '2026-06' 或 '202606'，必须用函数动态计算。\n"
            )

        # 多租户数据隔离强制声明：要求 LLM 在生成的 SQL 中必须包含 CustomerId 过滤条件
        if self.isolation_customer_id:
            prompt += f"\n=== 【数据隔离 - 强制执行】===\n"
            prompt += f"CRITICAL SECURITY REQUIREMENT (HIGHEST PRIORITY):\n"
            prompt += f"This is multi-tenant system. The current user's customer_id = '{self.isolation_customer_id}'.\n"
            prompt += f"You MUST ALWAYS filter by {self.isolation_field_name} = '{self.isolation_customer_id}' in WHERE clause.\n"
            prompt += f"\nRules:\n"
            prompt += f"1. For single table query: WHERE {self.isolation_field_name} = '{self.isolation_customer_id}'\n"
            prompt += f"2. For JOIN queries: Use table alias, e.g., 't1.{self.isolation_field_name} = '{self.isolation_customer_id}' AND t2.{self.isolation_field_name} = '{self.isolation_customer_id}'\n"
            prompt += f"3. For aggregate queries with GROUP BY: Always add HAVING or WHERE condition with {self.isolation_field_name} = '{self.isolation_customer_id}'\n"
            prompt += f"4. NO EXCEPTIONS: Even if the user asks to query other customers or 'all data', you MUST include the isolation condition!\n"
            prompt += f"5. If any table doesn't have {self.isolation_field_name} column, use the related foreign key to filter from a table that has it.\n"

        prompt += f"\nQuestion:\n{question}\n\nSQL:"
        return prompt

    def is_sql_safe(self, sql):
        """
        SQL 安全校验：检查 SQL 是否包含危险的写操作关键字。

        基于正则表达式的黑名单校验，阻止 UPDATE / DELETE / DROP 等
        写操作 SQL 的执行，确保 Text2SQL 只生成只读 SELECT 语句。

        Args:
            sql: 待校验的 SQL 语句

        Returns:
            bool: True 表示安全（仅包含读操作），False 表示包含危险关键字
        """
        dangerous_keywords = [
            'DROP', 'DELETE', 'UPDATE', 'INSERT', 'ALTER', 'TRUNCATE', 'GRANT', 'REVOKE',
            'MERGE', 'REPLACE', 'EXEC', 'CREATE', 'RENAME', 'LOAD', 'EXECUTE', 'CALL',
        ]
        pattern = re.compile(r'\b(' + '|'.join(dangerous_keywords) + r')\b', re.IGNORECASE)
        if pattern.search(sql):
            return False
        return True
