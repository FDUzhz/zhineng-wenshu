import os
import re
import json
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME

# ================= 脚本配置 =================
# 向量数据库存储路径
VECTOR_DB_PATH = os.path.join("./data", "chroma_db_42_mysql_fengling20191112")
# 中间产物：提取后的 JSON 文件路径
OUTPUT_JSON_PATH = os.path.join("../test", "rules.json")

# Markdown 规则文件路径
RULES_MD_PATH = os.path.join("../test/experience", "小蜂助手_平台指标定义_RAG版_v4_1.md")
SCHEMA_PROMPT_PATH = os.path.join("../test/experience", "database-schema-ai-prompt.md")
SCHEMA_V2_PATH = os.path.join("../test/experience", "database-schema-for-ai-v2.md")
# ============================================

def process_rule_chunk(chunk_text: str) -> str:
    """
    (保留原函数，用于处理包含 SQL 的指标文档)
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

def extract_rules():
    """阶段 1: 从 Markdown 文件提取规则并导出到 JSON"""
    print("🚀 开始执行: 提取并清洗 Markdown 规则...")
    valid_rules = []

    # ==========================================================
    # 🔴 文件 1：导入平台指标定义 (因已导入，现已屏蔽注释)
    # ==========================================================
    """
    if os.path.exists(RULES_MD_PATH):
        print(f"📖 正在解析文件: {RULES_MD_PATH}")
        with open(RULES_MD_PATH, 'r', encoding='utf-8') as f:
            content = f.read()
        blocks = re.split(r'\n(?=###\s+[A-Z]-\d{3})', content)
        for raw_chunk in blocks[1:]:
            chunk = raw_chunk.strip()
            if not chunk or len(chunk) < 20: continue
            clean_rule_text = process_rule_chunk(chunk)
            final_rule_text = f"[GLOBAL]\n{clean_rule_text}" if not clean_rule_text.startswith("[GLOBAL]") else clean_rule_text
            valid_rules.append(final_rule_text)
    """

    # ==========================================================
    # 🟢 文件 2：导入 AI Prompt 上下文 (硬性规则与禁忌)
    # ==========================================================
    if os.path.exists(SCHEMA_PROMPT_PATH):
        print(f"📖 正在精细解析文件: {SCHEMA_PROMPT_PATH}")
        with open(SCHEMA_PROMPT_PATH, 'r', encoding='utf-8') as f:
            content = f.read()
        
        # 按三级标题 (###) 进行原子级切块
        blocks = re.split(r'\n(?=###\s+)', content)
        
        for chunk in blocks:
            chunk = chunk.strip()
            title_match = re.match(r'###\s+(.*)', chunk)
            if not title_match:
                continue
                
            title = title_match.group(1).strip()
            
            # ⛔ 核心过滤：剔除所有对 AI 的指令废话和宏观大纲
            junk_titles = ["AI 使用说明", "硬性规则", "业务实体映射", "核心表速查", "常见误判与禁止事项", "推荐回答格式", "与完整文档的关系", "不要这样做"]
            if any(junk in title for junk in junk_titles):
                continue
                
            # 剥离标题，只保留纯净的业务内容
            content_body = re.sub(r'^###\s+.*\n', '', chunk).strip()
            if len(content_body) < 10:
                continue

            valid_rules.append({
                "tag": "[GLOBAL 核心设计原则]",
                "title": title,
                "content": content_body
            })

    # ==========================================================
    # 🟢 文件 3：导入 V2 数据库结构 (表结构与状态码字典)
    # ==========================================================
    if os.path.exists(SCHEMA_V2_PATH):
        print(f"📖 正在精细解析文件: {SCHEMA_V2_PATH}")
        with open(SCHEMA_V2_PATH, 'r', encoding='utf-8') as f:
            content = f.read()
            
        # 按三级 (###) 或四级 (#### 表:) 标题进行原子级切块
        blocks = re.split(r'\n(?=#{3,4}\s+)', content)
        
        for chunk in blocks:
            chunk = chunk.strip()
            title_match = re.match(r'#{3,4}\s+(.*)', chunk)
            if not title_match:
                continue
                
            title = title_match.group(1).strip()

            # ⛔ 核心过滤：剔除文档导航、附录、模型说明等周边废话
            junk_titles = ["文档导航", "核心业务概念", "表命名规范", "数据库关系ER图", "核心实体关系图", "会员积分流转关系", "总结", "核心表汇总", "关键特点", "AI Agent使用建议", "附录", "数据完整性说明", "重要修正说明", "结束语"]
            if any(junk in title for junk in junk_titles):
                continue

            content_body = re.sub(r'^#{3,4}\s+.*\n', '', chunk).strip()
            if len(content_body) < 10:
                continue

            # 智能打标签
            if "状态码字典" in title or "关键字段说明" in title:
                tag = "[GLOBAL 状态码枚举字典]"
            else:
                tag = "[SCHEMA 表结构定义]"

            valid_rules.append({
                "tag": tag,
                "title": title,
                "content": content_body
            })

    # ==========================================================
    # 导出到 JSON 文件
    # ==========================================================
    os.makedirs(os.path.dirname(OUTPUT_JSON_PATH), exist_ok=True)
    with open(OUTPUT_JSON_PATH, 'w', encoding='utf-8') as f:
        # ensure_ascii=False 保证中文字符正常显示，indent=2 保证可读性
        json.dump(valid_rules, f, ensure_ascii=False, indent=2)

    print(f"✅ 提取完成！共提取 {len(valid_rules)} 条规则。")
    print(f"📂 已保存至: {OUTPUT_JSON_PATH}\n你可以先去该文件检查/修改，确认无误后再执行 import_rules()。\n")


def import_rules():
    """阶段 2: 从 JSON 文件读取规则并导入到 ChromaDB"""
    print("🚀 开始执行: 从 JSON 导入规则到向量数据库...")
    
    if not os.path.exists(OUTPUT_JSON_PATH):
        print(f"❌ 错误: 找不到文件 {OUTPUT_JSON_PATH}。请先执行 extract_rules()。")
        return

    # 读取 JSON 数据
    with open(OUTPUT_JSON_PATH, 'r', encoding='utf-8') as f:
        rules_to_import = json.load(f)

    if not rules_to_import:
        print("⚠️ JSON 文件为空，没有需要导入的规则。")
        return

    print("🔌 初始化向量数据库连接...")
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})
    vn.connect_to_sqlite(os.path.join(VECTOR_DB_PATH, "vanna.sqlite"))

    success_count = 0
    for idx, rule in enumerate(rules_to_import, 1):
        try:
            print(f"正在导入第 {idx}/{len(rules_to_import)} 条数据入 ChromaDB...")
            vn.train(documentation=rule)
            success_count += 1
        except Exception as e:
            print(f"❌ 导入失败 (第 {idx} 条): {e}")

    print(f"🎉 RAG 规则知识库扩充完毕！本次成功导入: {success_count} 条规则。\n")


if __name__ == "__main__":
    # ==========================================================
    # 你可以自由注释以下两个函数，控制执行流程
    # ==========================================================
    
    # 第 1 步：解析 MD 文件，导出到 ../test/rules.json 供人工检查
    # extract_rules()

    # 第 2 步：人工检查 json 无误后，将 json 里的数组一条条打入向量数据库
    import_rules()