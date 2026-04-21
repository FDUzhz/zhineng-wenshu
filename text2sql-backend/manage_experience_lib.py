import os
import re
import json
import random
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME

# ================= 配置区域 =================
# 向量数据库路径
VECTOR_DB_PATH = os.path.join("./data", "chroma_db_42_mysql_fengling20191112")
# 原始 MD 文件路径
RULES_MD_PATH = os.path.join("../test/experience", "小蜂助手_平台指标定义_RAG版_v4_1.md")
# 训练集比例 (0.8 表示 80% 的 SQL 存入经验库作为 Few-shot，20% 留作测试)
TRAIN_RATIO = 0.8
# 导出的测试用例文件
TEST_CASES_PATH = os.path.join("../test", "evaluation_test_cases.json")
# ============================================

def extract_sql_pairs_from_md(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 正则解释：
    # 1. 匹配 ### 指标标题 
    # 2. 匹配可能存在的 别名
    # 3. 匹配中间任何内容
    # 4. 匹配 ```sql ... ``` 块
    pattern = re.compile(
        r'###\s+([^\n]+).*?(?:\*\*别名\*\*: ([^\n]+))?.*?```sql\n(.*?)\n```', 
        re.DOTALL | re.IGNORECASE
    )
    
    matches = pattern.findall(content)
    pairs = []
    
    for title, alias, sql in matches:
        title = title.strip()
        sql = sql.strip()
        # 优先使用别名作为问题描述，如果没有则使用标题
        question = alias.strip() if alias else title
        # 清洗标题中的 ID (如 M-005) 
        question = re.sub(r'^[A-Z]-\d{3}\s*·\s*', '', question)
        
        pairs.append({
            "question": f"查询{question}",
            "sql": sql,
            "indicator": title
        })
    
    return pairs

def run_import():
    print(f"正在分析文件: {RULES_MD_PATH}...")
    all_pairs = extract_sql_pairs_from_md(RULES_MD_PATH)
    print(f"✅ 总计提取到 {len(all_pairs)} 组标准 SQL 经验。")

    # 随机打乱
    random.seed(42)
    random.shuffle(all_pairs)

    # 切分数据集
    split_idx = int(len(all_pairs) * TRAIN_RATIO)
    train_set = all_pairs[:split_idx]
    test_set = all_pairs[split_idx:]

    print(f"📊 切分结果：训练集(经验库) {len(train_set)} 条，测试集 {len(test_set)} 条。")

    # 初始化 Vanna
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})

    # 1. 导入训练集到 SQL Pairs
    print("\n🚀 正在将训练集打入 L2 经验库 (BAAI/bge-m3 向量化)...")
    for item in train_set:
        try:
            # Vanna 的训练接口会将其存入专门的 SQL 向量集合中
            vn.train(question=item['question'], sql=item['sql'])
            print(f"  [已导入] {item['indicator']}")
        except Exception as e:
            print(f"  [失败] {item['indicator']}: {e}")

    # 2. 导出测试集为 JSON，供后期 evaluate_llms.py 使用
    print(f"\n📝 正在导出测试集到: {TEST_CASES_PATH}")
    with open(TEST_CASES_PATH, 'w', encoding='utf-8') as f:
        json.dump(test_set, f, ensure_ascii=False, indent=2)

    print("\n🎉 经验库更新完成！你现在可以针对测试集进行准确率对比了。")

if __name__ == "__main__":
    run_import()