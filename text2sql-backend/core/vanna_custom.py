import os
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
import json
import re
import sqlite3
import os
from vanna.openai import OpenAI_Chat
from vanna.chromadb import ChromaDB_VectorStore
from chromadb.utils import embedding_functions


def normalize_customer_id(customer_id):
    """兼容历史数据：若写成 cust_xxx，统一转成 xxx。"""
    if customer_id is None:
        return None
    raw = str(customer_id).strip()
    if not raw:
        return None
    if raw.lower().startswith("cust_") and len(raw) > 5:
        return raw[5:]
    return raw

def _preload_global_bge_embedding():
    """全局预加载 BAAI/bge-m3，优先国内镜像，失败后回退官方源。"""
    print("🧠 正在全局预加载 BAAI/bge-m3 向量模型到内存...")

    mirror_endpoint = os.getenv("BGE_M3_MIRROR_ENDPOINT", "https://hf-mirror.com").strip()
    official_endpoint = os.getenv("BGE_M3_OFFICIAL_ENDPOINT", "https://huggingface.co").strip()
    endpoint_candidates = []

    if mirror_endpoint:
        endpoint_candidates.append(("国内镜像", mirror_endpoint))
    if official_endpoint and official_endpoint != mirror_endpoint:
        endpoint_candidates.append(("官方源", official_endpoint))
    if not endpoint_candidates:
        endpoint_candidates.append(("默认源", ""))

    original_hf_endpoint = os.environ.get("HF_ENDPOINT")
    last_error = None

    for source_name, endpoint in endpoint_candidates:
        try:
            if endpoint:
                os.environ["HF_ENDPOINT"] = endpoint
                print(f"🌐 尝试从{source_name}加载模型: {endpoint}")
            else:
                os.environ.pop("HF_ENDPOINT", None)
                print(f"🌐 尝试从{source_name}加载模型")

            global_ef = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="BAAI/bge-m3"
            )
            print(f"✅ 全局向量模型加载完毕（来源：{source_name}）")
            return global_ef
        except Exception as e:
            last_error = e
            print(f"⚠️ {source_name}加载失败，将尝试下一个源: {e}")

    if original_hf_endpoint:
        os.environ["HF_ENDPOINT"] = original_hf_endpoint
    else:
        os.environ.pop("HF_ENDPOINT", None)

    raise RuntimeError(f"BAAI/bge-m3 预加载失败: {last_error}")


GLOBAL_BGE_EF = _preload_global_bge_embedding()


def _collect_embedding_names(node, names):
    if isinstance(node, dict):
        if node.get("embedding_function", {}).get("name"):
            names.add(node["embedding_function"]["name"])
        for value in node.values():
            _collect_embedding_names(value, names)
    elif isinstance(node, list):
        for item in node:
            _collect_embedding_names(item, names)


def _persisted_embedding_names(path):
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
                if '"name":"default"' in schema_str:
                    names.add("default")
                if '"name":"sentence_transformer"' in schema_str:
                    names.add("sentence_transformer")
    except Exception as e:
        print(f"⚠️ 读取 Chroma 向量库配置失败，将交由 Chroma 初始化处理: {e}")

    return names


def _resolve_bge_vector_path(config):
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
            "⚠️ 检测到历史 Chroma 向量库使用的 embedding 与 BAAI/bge-m3 不兼容 "
            f"({', '.join(sorted(incompatible_embeddings))})，已切换到新的向量目录: {bge_path}"
        )
        config["path"] = bge_path

    return config

class CustomizedVanna(ChromaDB_VectorStore, OpenAI_Chat):
    def __init__(self, client=None, config=None):
        if config is None:
            config = {}
            
        # 初始化 BAAI/bge-m3 向量化模型
        # 首次运行会自动从 HuggingFace/ModelScope 下载模型文件到本地 (~2.2GB)
        # bge_ef = embedding_functions.SentenceTransformerEmbeddingFunction(
        #     model_name="BAAI/bge-m3"
        # )
        # 将自定义的 embedding function 塞入 config
        config['embedding_function'] = GLOBAL_BGE_EF
        config = _resolve_bge_vector_path(config)

        ChromaDB_VectorStore.__init__(self, config=config)
        OpenAI_Chat.__init__(self, client=client, config=config)
        self.dialect = config.get('dialect', 'mysql')
        self.isolation_customer_id = normalize_customer_id(config.get('isolation_customer_id', None))  # 租户对应的 CustomerId
        self.isolation_field_name = config.get('isolation_field_name', 'CustomerId')  # 数据库中的隔离字段名

    def generate_prompt(self, question, ddl, documentation=None, examples=None):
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
        
        # 添加强制数据隔离指令
        if self.isolation_customer_id:
            prompt += f"\n=== 【数据隔离 - 强制执行】===\n"
            prompt += f"⚠️ CRITICAL SECURITY REQUIREMENT (HIGHEST PRIORITY):\n"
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
        dangerous_keywords = ['DROP', 'DELETE', 'UPDATE', 'INSERT', 'ALTER', 'TRUNCATE', 'GRANT', 'REVOKE']
        pattern = re.compile(r'\b(' + '|'.join(dangerous_keywords) + r')\b', re.IGNORECASE)
        if pattern.search(sql): return False
        return True
    
