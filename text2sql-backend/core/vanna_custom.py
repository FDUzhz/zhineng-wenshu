import re
from vanna.openai import OpenAI_Chat
from vanna.chromadb import ChromaDB_VectorStore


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

class CustomizedVanna(ChromaDB_VectorStore, OpenAI_Chat):
    def __init__(self, client=None, config=None):
        ChromaDB_VectorStore.__init__(self, config=config)
        OpenAI_Chat.__init__(self, client=client, config=config)
        self.dialect = config.get('dialect', 'sqlite')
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
    
    def validate_isolation(self, sql: str) -> bool:
        """验证 SQL 中是否包含正确的数据隔离条件"""
        if not self.isolation_customer_id:
            return True  # 如果没有配置隔离条件，则跳过验证
        
        # 检查 SQL 中是否包含隔离字段和客户 ID
        pattern = re.compile(
            rf"{self.isolation_field_name}\s*=\s*['\"]?{re.escape(self.isolation_customer_id)}['\"]?",
            re.IGNORECASE
        )
        return bool(pattern.search(sql))