import os
import re
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME

# ================= 脚本配置 =================
# 向量数据库存储路径
VECTOR_DB_PATH = os.path.join("./data", "chroma_db_42_mysql_fengling20191112")
# 需要导入的 Markdown 规则文件路径
RULES_MD_PATH = os.path.join("../test/experience", "小蜂助手_平台指标定义_RAG版_v4_1.md")
# ============================================

def process_rule_chunk(chunk_text: str) -> str:
    """
    清洗规则：提取 SQL 块中的注释，剥离真实 SQL 语句，
    并将注释与原业务说明无缝合并为一段纯文本。
    """
    sql_block_pattern = re.compile(r'```sql\n(.*?)\n```', re.DOTALL | re.IGNORECASE)
    
    def replace_with_comments(match):
        sql_code = match.group(1)
        comments = re.findall(r'(?:--|#)\s*(.*)', sql_code)
        if comments:
            return "\n【计算逻辑补充说明】：\n- " + "\n- ".join(comments)
        return ""
        
    processed_text = sql_block_pattern.sub(replace_with_comments, chunk_text)
    processed_text = re.sub(r'\n{3,}', '\n\n', processed_text)
    return processed_text.strip()

def extract_and_import_rules():
    print(f"正在连接向量库: {VECTOR_DB_PATH}")
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})
    
    if not os.path.exists(RULES_MD_PATH):
        print(f"❌ 找不到文件: {RULES_MD_PATH}")
        return

    with open(RULES_MD_PATH, 'r', encoding='utf-8') as f:
        content = f.read()

    # ================= 核心修改点 =================
    # 使用正则匹配 "### [字母]-[数字]" 作为分隔符
    # 例如：### M-001, ### C-002
    # 这将完美丢弃文档头部的所有全局规则、说明和速查表，仅提取原子化的业务指标
    blocks = re.split(r'\n(?=###\s+[A-Z]-\d{3})', content)
    
    valid_rules = []
    
    # 丢弃第一个 block，因为它是第一个指标之前的所有内容（包括全局规则和表结构说明）
    for raw_chunk in blocks[1:]:
        chunk = raw_chunk.strip()
        if not chunk or len(chunk) < 20:
            continue
            
        clean_rule_text = process_rule_chunk(chunk)
        
        # 统一打上全局作用域标签，兼容 chat.py 的拦截逻辑
        if not clean_rule_text.startswith("[GLOBAL]"):
            final_rule_text = f"[GLOBAL]\n{clean_rule_text}"
        else:
            final_rule_text = clean_rule_text
            
        valid_rules.append(final_rule_text)

    print(f"✅ 成功提取出 {len(valid_rules)} 条高纯度业务指标规则（已自动过滤全局说明和 Markdown 表格碎片）。")

    success_count = 0
    for idx, rule in enumerate(valid_rules, 1):
        try:
            print(f"正在导入第 {idx}/{len(valid_rules)} 条规则...")
            preview = rule.split('\n')[1][:30] if len(rule.split('\n'))>1 else rule[:30]
            print(f"  -> 预览: {preview}...")
            
            vn.train(documentation=rule)
            success_count += 1
        except Exception as e:
            print(f"❌ 导入第 {idx} 条规则时失败: {e}")

    print(f"\n🎉 导入完成！成功将 {success_count}/{len(valid_rules)} 条规则打入 ChromaDB。")

if __name__ == "__main__":
    extract_and_import_rules()