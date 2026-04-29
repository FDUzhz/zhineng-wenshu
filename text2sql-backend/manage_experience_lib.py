import os
import re
import json
import random

# ================= 配置区域 =================
RULES_MD_PATH = os.path.join("../test/experience", "小蜂助手_平台指标定义_RAG版_v4_1.md")
TRAIN_RATIO = 0.7
TRAIN_CASES_PATH = os.path.join("../test", "evaluation_train_cases.json")
TEST_CASES_PATH = os.path.join("../test", "evaluation_test_cases.json")
# ============================================

def parse_md_to_pairs(file_path):
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 按照 markdown 的三级标题进行物理块切割
    blocks = content.split('\n### ')
    pairs = []
    
    for block in blocks[1:]:
        lines = block.split('\n')
        title = lines[0].strip()
        
        # 严格过滤废话章节，只保留类似于 M-001 或 K-008 这种正式指标定义
        if not re.match(r'^[A-Z]-\d{3}', title):
            continue
            
        # 提取 SQL 代码块内容 (保留原汁原味)
        sql_match = re.search(r'```sql\n(.*?)\n```', block, re.DOTALL | re.IGNORECASE)
        if not sql_match:
            continue
            
        raw_sql = sql_match.group(1).strip()
        
        # 清洗主标题备用 (例如: "M-001 · 注册会员数" -> "注册会员数")
        clean_title = re.sub(r'^[A-Z]-\d{3}\s*·\s*', '', title)
        
        # 提取别名
        alias_match = re.search(r'\*\*别名\*\*:\s*([^\n]+)', block)
        if alias_match:
            alias_str = alias_match.group(1).strip()
            # 💡 核心修复：按顿号、逗号、斜杠等分隔符将多个别名切开
            aliases = re.split(r'[、,，/]', alias_str)
            # 去除首尾空格并过滤掉空字符
            aliases = [a.strip() for a in aliases if a.strip()]
            
            # 把主标题也加入候选池，让提问方式更丰富
            candidates = aliases + [clean_title]
            
            # 随机挑选一种人类的说法
            base_question = random.choice(candidates)
        else:
            base_question = clean_title
        
        # 组装问题（如果原句没有“查询”两字，则稍微润色一下加上，否则直接使用）
        question = base_question if "查询" in base_question else f"查询{base_question}"
        
        pairs.append({
            "question": question,
            "sql": raw_sql,
            "indicator": title
        })
        
    return pairs

def run_export():
    print(f"🚀 正在从 {RULES_MD_PATH} 原汁原味地提取数据...")
    
    # 设定随机种子保证切分稳定，但会让别名抽取也固定。
    # 评测场景下，固定 seed 是好习惯，保证每次生成的测试集完全一致。
    random.seed(42)
    
    all_pairs = parse_md_to_pairs(RULES_MD_PATH)
    
    print(f"✅ 总计提取到 {len(all_pairs)} 组原始 SQL 经验。")

    # 随机打乱以保证切分分布均匀
    random.shuffle(all_pairs)

    # 按照 0.7 的比例极其纯粹地切分数据集
    split_idx = int(len(all_pairs) * TRAIN_RATIO)
    train_set = all_pairs[:split_idx]
    test_set = all_pairs[split_idx:]
    
    # 导出文件
    os.makedirs(os.path.dirname(TRAIN_CASES_PATH), exist_ok=True)
    
    with open(TRAIN_CASES_PATH, 'w', encoding='utf-8') as f:
        json.dump(train_set, f, ensure_ascii=False, indent=2)

    with open(TEST_CASES_PATH, 'w', encoding='utf-8') as f:
        json.dump(test_set, f, ensure_ascii=False, indent=2)

    print(f"✅ 数据集切分完成！")
    print(f"📊 训练集(经验源): {len(train_set)} 条 (占 {TRAIN_RATIO*100}%)")
    print(f"📊 测试集(测试用): {len(test_set)} 条\n")

if __name__ == "__main__":
    run_export()