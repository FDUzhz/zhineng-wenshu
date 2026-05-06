import os
import re
import json
import pandas as pd
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME

# ================= 脚本配置 =================
# 向量数据库存储路径 (按实际情况修改)
VECTOR_DB_PATH = os.path.join("./data", "chroma_db_42_mysql_fengling20191112")
OUTPUT_JSON_PATH = os.path.join("../test", "rules_v4.json")

# 两个方言版本的 Markdown 文件路径
MYSQL_MD_PATH = os.path.join("../test/experience", "小蜂助手_平台指标定义_RAG版_v4_1.md")
CK_MD_PATH = os.path.join("../test/experience", "小蜂助手_平台指标定义_ClickHouse版_v4_1.md")
# ============================================

def clear_rules():
    """阶段 0: 清除向量库中所有的 documentation 规则，归零环境"""
    print("🗑️  开始执行: 清空向量数据库中的历史规则...")
    
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})
    vn.connect_to_sqlite(os.path.join(VECTOR_DB_PATH, "vanna.sqlite"))
    
    try:
        df = vn.get_training_data()
        if df is not None and not df.empty:
            # 过滤出所有以 documentation 形式存入的规则
            docs_to_delete = df[df['training_data_type'] == 'documentation']
            if docs_to_delete.empty:
                print("⚠️  当前向量库中没有发现 documentation 类型的规则。")
                return
                
            print(f"🔎 发现 {len(docs_to_delete)} 条历史文档，正在逐条删除...")
            for index, row in docs_to_delete.iterrows():
                vn.remove_training_data(id=row['id'])
            print("✅ 历史规则清空完毕，向量库现在是干净的！")
        else:
            print("⚠️  向量库为空，无需清空。")
    except Exception as e:
        print(f"❌ 清空规则时发生异常: {e}")


def extract_rules():
    """阶段 1: 智能解析两份 Markdown，区分 MySQL 和 ClickHouse 导出到 JSON"""
    print("🚀 开始执行: 提取双库引擎的业务规则...")
    valid_rules = []

    def _parse_md_file(file_path, dialect_tag):
        if not os.path.exists(file_path):
            print(f"❌ 找不到文件: {file_path}")
            return
            
        print(f"📖 正在解析 [{dialect_tag}] 文件: {os.path.pathsep.join(os.path.split(file_path))}")
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
            
        # --- 1. 提取文档顶部的全局规则 (通常在第一个 ### 之前) ---
        blocks = re.split(r'\n(?=###\s+[A-Z]-\d{3})', content)
        head_content = blocks[0]
        
        # 使用正则将头部的“硬性规则/语法速查”抓出来
        global_match = re.search(r'(## ⚠️ 全局硬性规则.*?|## ClickHouse vs MySQL 语法速查.*?)(?=\n---|###|$)', head_content, re.DOTALL)
        if global_match:
            global_text = global_match.group(1).strip()
            valid_rules.append({
                "tag": f"[GLOBAL 核心规范 - {dialect_tag}]",
                "title": f"全局语法与约定 ({dialect_tag})",
                "content": global_text
            })

        # --- 2. 提取原子化的指标块 ---
        for chunk in blocks[1:]:
            chunk = chunk.strip()
            if not chunk: continue
            
            title_match = re.match(r'###\s+([A-Z]-\d{3}.*)', chunk)
            if not title_match: continue
                
            title = title_match.group(1).strip()
            content_body = re.sub(r'^###\s+.*\n', '', chunk).strip()
            
            # 剥离多余的水平分割线
            content_body = content_body.replace('---\n', '').strip()
            
            valid_rules.append({
                "tag": f"[SCHEMA 业务指标定义 - {dialect_tag}]",
                "title": title,
                "content": content_body
            })

    # 分别解析两个文件
    _parse_md_file(MYSQL_MD_PATH, "MySQL")
    _parse_md_file(CK_MD_PATH, "ClickHouse")

    # 导出到 JSON
    os.makedirs(os.path.dirname(OUTPUT_JSON_PATH), exist_ok=True)
    with open(OUTPUT_JSON_PATH, 'w', encoding='utf-8') as f:
        json.dump(valid_rules, f, ensure_ascii=False, indent=4)

    print(f"✅ 提取完成！共提取 {len(valid_rules)} 条带有方言标签的高纯度规则。")
    print(f"📂 已保存至: {OUTPUT_JSON_PATH}\n(建议：去这个文件里巡检一下，然后再执行 import_rules)\n")


def import_rules():
    """阶段 2: 从 JSON 文件读取规则并导入到 ChromaDB"""
    print("🚀 开始执行: 从 JSON 导入规则到向量数据库...")
    
    if not os.path.exists(OUTPUT_JSON_PATH):
        print(f"❌ 错误: 找不到文件 {OUTPUT_JSON_PATH}。请先执行 extract_rules()。")
        return

    with open(OUTPUT_JSON_PATH, 'r', encoding='utf-8') as f:
        rules_to_import = json.load(f)

    if not rules_to_import:
        print("⚠️ JSON 文件为空，没有需要导入的规则。")
        return

    print("🔌 初始化向量数据库连接...")
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})
    vn.connect_to_sqlite(os.path.join(VECTOR_DB_PATH, "vanna.sqlite"))

    success_count = 0
    for idx, rule_obj in enumerate(rules_to_import, 1):
        try:
            # 【重要】将 Tag、标题、内容组装为一段完整的文本交给向量模型
            # 加上显著的方言声明，防止 LLM 在写 SQL 时混淆函数语法
            final_documentation = (
                f"{rule_obj['tag']}\n"
                f"【{rule_obj['title']}】\n"
                f"{rule_obj['content']}"
            )
            
            print(f"正在导入第 {idx}/{len(rules_to_import)} 条... ({rule_obj['tag']} {rule_obj['title'][:15]}...)")
            vn.train(documentation=final_documentation)
            success_count += 1
        except Exception as e:
            print(f"❌ 导入失败 (第 {idx} 条): {e}")

    print(f"🎉 RAG 规则知识库扩充完毕！本次成功导入: {success_count} 条规则。\n")


if __name__ == "__main__":
    # ==========================================================
    # 调试控制台：通过注释控制执行的步骤
    # ==========================================================
    
    # 【步骤 0】：如果想从零开始，清空向量库里之前所有的规则
    clear_rules()

    # 【步骤 1】：解析两个 MD 文件，输出到 rules_v4.json 供人工审查
    # extract_rules()

    # 【步骤 2】：人工审查 JSON 没问题后，取消此行注释进行注入
    # import_rules()