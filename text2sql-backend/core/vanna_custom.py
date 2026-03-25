import re
from vanna.openai import OpenAI_Chat
from vanna.chromadb import ChromaDB_VectorStore

class CustomizedVanna(ChromaDB_VectorStore, OpenAI_Chat):
    def __init__(self, client=None, config=None):
        ChromaDB_VectorStore.__init__(self, config=config)
        OpenAI_Chat.__init__(self, client=client, config=config)
        self.dialect = config.get('dialect', 'sqlite')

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
        prompt += f"\nQuestion:\n{question}\n\nSQL:"
        return prompt

    def is_sql_safe(self, sql):
        dangerous_keywords = ['DROP', 'DELETE', 'UPDATE', 'INSERT', 'ALTER', 'TRUNCATE', 'GRANT', 'REVOKE']
        pattern = re.compile(r'\b(' + '|'.join(dangerous_keywords) + r')\b', re.IGNORECASE)
        if pattern.search(sql): return False
        return True