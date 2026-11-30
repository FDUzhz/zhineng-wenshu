import os
import re
import json
import requests
from tqdm import tqdm

# ================= 脚本配置 =================
BASE_URL = "http://localhost:8080"
# 指标定义文件路径（根据实际文件名调整）
FILES_TO_PARSE = [
    "experience/小蜂助手_平台指标定义_ClickHouse版_v4_1.md",
    "experience/小蜂助手_平台指标定义_RAG版_v4_1.md"  # MySQL修正版
]
JSON_OUTPUT_PATH = "terms.json"

# API 默认参数
DEFAULT_PAYLOAD = {
    "username": "admin42",
    "scope": "global",
    "tenant_id": "42"
}

token = os.getenv("EVAL_AUTH_TOKEN", "").strip()
if not token:
    raise SystemExit("请设置 EVAL_AUTH_TOKEN 后再运行导入。")
if not token.lower().startswith("bearer "):
    token = f"Bearer {token}"
HEADERS = {"Authorization": token}

# ============================================

def clear_existing_terms():
    """
    函数 1：清除已有的所有业务术语文档
    逻辑：先获取所有训练数据，筛选出类型为 'doc' 的条目并删除
    """
    print("🧹 正在获取现有训练数据以清理术语...")
    try:
        # 获取所有训练项
        res = requests.get(f"{BASE_URL}/api/training", headers=HEADERS)
        if res.status_code != 200:
            print(f"❌ 获取列表失败: {res.text}")
            return

        items = res.json()
        # 筛选出 training_data_type 为 'documentation' 的术语（文档）
        # 如果你的后端返回格式不同，请根据实际 key 调整，这里假设 items 是列表
        doc_items = [item for item in items if item.get('training_data_type') == 'documentation']
        
        if not doc_items:
            print("✨ 知识库中没有现存术语，无需清理。")
            return

        print(f"发现 {len(doc_items)} 条现有术语，开始删除...")
        for item in tqdm(doc_items, desc="清理进度"):
            item_id = item.get('id')
            requests.delete(f"{BASE_URL}/api/training/{item_id}", headers=HEADERS)
        
        print("✅ 历史术语清理完毕。")
    except Exception as e:
        print(f"⚠️ 清理过程出错 (可能由于接口不存在): {e}")

def extract_terms_to_json():
    """
    函数 2：提取 MD 中的所有术语并保存到 JSON
    逻辑：
    1. 忽略“全局规则”部分。
    2. 按 '### [字母]-[数字]' 分割块。
    3. 剥离所有 ```sql ... ``` 块。
    4. 移除“计算公式”、“按...拆分”等 SQL 引导行。
    """
    print("🚀 开始提炼指标术语...")
    all_terms = []
    seen_ids = set() # 用于简单的去重（ClickHouse 和 MySQL 定义通常一致）

    for file_name in FILES_TO_PARSE:
        if not os.path.exists(file_name):
            print(f"⚠️ 跳过文件: {file_name} (未找到)")
            continue
        
        print(f"📖 正在解析: {file_name}")
        with open(file_name, 'r', encoding='utf-8') as f:
            content = f.read()

        # 1. 过滤掉全局规则部分（通常在第一个指标 ### 出现之前的内容）
        # 我们直接按指标标识符分割
        blocks = re.split(r'\n(?=###\s+[A-Z]-\d{3})', content)
        
        # blocks[0] 通常是文档头和规则，跳过
        for raw_block in blocks[1:]:
            block = raw_block.strip()
            if not block:
                continue

            # 提取术语 ID (如 M-001) 作为去重标识
            term_id_match = re.search(r'###\s+([A-Z]-\d{3})', block)
            if term_id_match:
                term_id = term_id_match.group(1)
                # 如果已经处理过该 ID 的术语（例如在 ClickHouse 版里处理过），则跳过
                # 这样可以确保术语定义只有一份，不会因为文件版本多而冗余
                if term_id in seen_ids:
                    continue
                seen_ids.add(term_id)

            # --- 清洗过程 ---
            # a. 移除所有的 SQL 代码块
            clean_block = re.sub(r'```sql[\s\S]*?```', '', block)
            
            # b. 移除与 SQL 相关的引导标题行
            # 匹配形如 **计算公式**: 或 **按...拆分**: 的行
            clean_block = re.sub(r'\*\*计算公式\*\*:\s*', '', clean_block)
            clean_block = re.sub(r'\*\*按.*拆分\*\*:\s*', '', clean_block)
            
            # c. 移除多余的空行
            clean_block = re.sub(r'\n{3,}', '\n\n', clean_block).strip()

            if clean_block:
                all_terms.append(clean_block)

    # 保存到 JSON
    with open(JSON_OUTPUT_PATH, 'w', encoding='utf-8') as f:
        json.dump(all_terms, f, ensure_ascii=False, indent=2)
    
    print(f"✅ 术语提炼完成！共提取 {len(all_terms)} 条术语，已保存至 {JSON_OUTPUT_PATH}")

def import_terms_from_json():
    """
    函数 3：读取 JSON 注入到后端“业务规则与术语”中
    接口：POST /api/train_doc
    """
    if not os.path.exists(JSON_OUTPUT_PATH):
        print(f"❌ 找不到 {JSON_OUTPUT_PATH}，请先执行提取函数。")
        return

    with open(JSON_OUTPUT_PATH, 'r', encoding='utf-8') as f:
        terms = json.load(f)

    print(f"📤 正在注入 {len(terms)} 条术语到平台知识库...")
    success_count = 0
    
    for term_content in tqdm(terms, desc="注入进度"):
        payload = {
            "content": term_content,
            **DEFAULT_PAYLOAD
        }
        try:
            res = requests.post(f"{BASE_URL}/api/train_doc", json=payload, headers=HEADERS)
            if res.status_code == 200:
                success_count += 1
            else:
                print(f"⚠️ 某条导入失败: {res.text}，status_code: {res.status_code}")
        except Exception as e:
            print(f"❌ 注入请求发生错误: {e}")

    print(f"🎉 任务完成！成功注入 {success_count} 条术语。")

if __name__ == "__main__":
    # --- 分步调试区 ---
    # 步骤 1: 清理旧数据（可选，建议在重置知识库时开启）
    # clear_existing_terms()

    # 步骤 2: 从 MD 提取术语
    # extract_terms_to_json()

    # 步骤 3: 导入到后端
    import_terms_from_json()
