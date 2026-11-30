import os
import re
import json
import requests
import random
from tqdm import tqdm

# ================= 脚本配置 =================
BASE_URL = "http://localhost:8080"
# 指标定义文件路径
FILES_TO_PARSE = [
    "./experience/小蜂助手_平台指标定义_ClickHouse版_v4_1.md",
    # "./experience/小蜂助手_平台指标定义_RAG版_v4_1.md"  # MySQL修正版
]
ALL_SQLS_JSON = "all_sqls.json"
INJECTED_JSON = "injected_sqls.json"
REMAINING_JSON = "remaining_sqls.json"

# API 认证与默认参数
token = os.getenv("EVAL_AUTH_TOKEN", "").strip()
if not token:
    raise SystemExit("请设置 EVAL_AUTH_TOKEN 后再运行导入。")
if not token.lower().startswith("bearer "):
    token = f"Bearer {token}"
HEADERS = {"Authorization": token}
TENANT_ID = "42"

# ============================================

def clear_existing_sqls():
    """
    函数 1：清除已有的所有标准 SQL 经验
    逻辑：获取所有训练数据，筛选出类型为 'sql' 的条目并删除
    """
    print("🧹 正在清理现有标准 SQL 经验库...")
    try:
        res = requests.get(f"{BASE_URL}/api/training", headers=HEADERS)
        if res.status_code != 200:
            print(f"❌ 获取列表失败: {res.text}")
            return

        items = res.json()
        # 筛选出 training_data_type 为 'sql' 的记录
        sql_items = [item for item in items if item.get('training_data_type') == 'sql']
        
        if not sql_items:
            print("✨ 经验库中没有现存 SQL，无需清理。")
            return

        print(f"发现 {len(sql_items)} 条 SQL 记录，开始删除...")
        for item in tqdm(sql_items, desc="清理进度"):
            requests.delete(f"{BASE_URL}/api/training/{item.get('id')}", headers=HEADERS)
        
        print("✅ 历史 SQL 经验清理完毕。")
    except Exception as e:
        print(f"⚠️ 清理过程出错: {e}")

def extract_sqls_to_json():
    """
    函数 2：提取 MD 中的所有 SQL 并保存到 JSON
    逻辑：
    1. 识别指标名称（如 注册会员数）。
    2. 识别 SQL 引导词（如 计算公式、按渠道拆分）。
    3. 组合生成提问语。
    """
    print("🚀 开始从文档提取标准 SQL...")
    extracted_data = []

    for file_name in FILES_TO_PARSE:
        if not os.path.exists(file_name):
            print(f"⚠️ 跳过文件: {file_name} (未找到)")
            continue
        
        print(f"📖 正在解析: {file_name}")
        with open(file_name, 'r', encoding='utf-8') as f:
            content = f.read()

        # 按指标块分割
        blocks = re.split(r'\n(?=###\s+[A-Z]-\d{3})', content)
        
        for block in blocks:
            # 1. 提取指标名称
            name_match = re.search(r'###\s+[A-Z]-\d{3}\s*·\s*([^\n\r]+)', block)
            if not name_match:
                continue
            indicator_name = name_match.group(1).strip()

            # 2. 匹配 SQL 块及其上方的引导语
            # 正则匹配 **引导语**: ```sql 代码 ```
            sql_pattern = re.compile(r'\*\*([^*:]+)\*\*:\s*[\n\r]*\s*```sql\s*([\s\S]+?)\s*```')
            matches = sql_pattern.findall(block)

            for action_desc, sql_code in matches:
                action_desc = action_desc.strip()
                
                # 3. 构造问题
                if "计算公式" in action_desc:
                    question = f"查询{indicator_name}"
                else:
                    # 将 "按...拆分" 或 "按...统计" 转换为 "按...查询..."
                    q_prefix = action_desc.replace("拆分", "查询").replace("统计", "查询")
                    question = f"{q_prefix}{indicator_name}"

                extracted_data.append({
                    "question": question,
                    "sql": sql_code.strip(),
                    "tenant_id": TENANT_ID
                })

    with open(ALL_SQLS_JSON, 'w', encoding='utf-8') as f:
        json.dump(extracted_data, f, ensure_ascii=False, indent=2)
    
    print(f"✅ SQL 提取完成！共计 {len(extracted_data)} 条，已保存至 {ALL_SQLS_JSON}")

def import_sqls_from_json(ratio=1.0):
    """
    函数 3：按比例注入标准 SQL 到平台
    参数 ratio: 0.0 到 1.0 之间的浮点数
    """
    if not os.path.exists(ALL_SQLS_JSON):
        print(f"❌ 找不到 {ALL_SQLS_JSON}，请先执行提取函数。")
        return

    with open(ALL_SQLS_JSON, 'r', encoding='utf-8') as f:
        all_sqls = json.load(f)

    if not all_sqls:
        print("⚠️ 没有可注入的 SQL。")
        return

    # 随机打乱以保证比例抽样的公平性
    random.shuffle(all_sqls)
    
    split_idx = int(len(all_sqls) * ratio)
    to_inject = all_sqls[:split_idx]
    remaining = all_sqls[split_idx:]

    print(f"📤 准备注入 {len(to_inject)} 条 SQL (比例: {ratio*100}%)，剩余 {len(remaining)} 条...")
    
    success_count = 0
    for item in tqdm(to_inject, desc="注入进度"):
        try:
            res = requests.post(f"{BASE_URL}/api/training", json=item, headers=HEADERS)
            if res.status_code == 200:
                success_count += 1
            else:
                print(f"⚠️ 导入失败: {res.text}")
        except Exception as e:
            print(f"❌ 请求异常: {e}")

    # 保存注入的和未注入的
    with open(INJECTED_JSON, 'w', encoding='utf-8') as f:
        json.dump(to_inject, f, ensure_ascii=False, indent=2)
    with open(REMAINING_JSON, 'w', encoding='utf-8') as f:
        json.dump(remaining, f, ensure_ascii=False, indent=2)

    print(f"🎉 任务完成！")
    print(f"   - 成功注入: {success_count} 条 (记录于 {INJECTED_JSON})")
    print(f"   - 未注入保留: {len(remaining)} 条 (记录于 {REMAINING_JSON})")

if __name__ == "__main__":
    # --- 分步执行区 ---
    
    # 步骤 1: 清理旧数据 (调试时建议开启)
    clear_existing_sqls()

    # 步骤 2: 提取 SQL
    extract_sqls_to_json()

    # 步骤 3: 注入 80% 的经验到 RAG 训练集
    import_sqls_from_json(ratio=0.8)