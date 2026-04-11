import json
import os
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME, DATA_DIR

# ================= 配置区域 =================
# 1. 你的 JSON 文件路径
JSON_FILE_PATH = '../test/business_rules.json'

# 2. 目标数据库的配置 (必须与你当前系统连接的库保持绝对一致！)
TENANT_ID = "42"  # 租户账号
DB_TYPE = "mysql"             # 数据库类型 (如 mysql, postgresql, sqlite)
DB_NAME = "fengling20191112"  # 替换为你正在使用的真实数据库名

# 动态拼接出 ChromaDB 的物理隔离路径
SAFE_DB_NAME = f"{DB_TYPE}_{DB_NAME}".replace(".", "_").replace("-", "_")
VECTOR_DB_PATH = os.path.join(DATA_DIR, f"chroma_db_{TENANT_ID}_{SAFE_DB_NAME}")
# ============================================

def import_rules():
    if not os.path.exists(JSON_FILE_PATH):
        print(f"❌ 找不到文件: {JSON_FILE_PATH}")
        return

    print(f"🚀 正在连接 RAG 向量库: {VECTOR_DB_PATH} ...")
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'dialect': DB_TYPE, 'path': VECTOR_DB_PATH})

    with open(JSON_FILE_PATH, 'r', encoding='utf-8') as f:
        rules = json.load(f)

    print(f"📦 发现 {len(rules)} 条业务规则，开始灌入...")
    
    success_count = 0
    for rule in rules:
        rule_name = rule.get("rule_name", "")
        rule_content = rule.get("rule_content", "")
        
        if not rule_name or not rule_content:
            continue
            
        # 强制加上 [GLOBAL] 前缀，确保 RAG 能把它当做全局规则读取
        final_text = f"[GLOBAL] {rule_name}: {rule_content}"
        
        try:
            vn.train(documentation=final_text)
            print(f"✅ 成功录入: {rule_name}")
            success_count += 1
        except Exception as e:
            print(f"❌ 录入失败 [{rule_name}]: {e}")

    print("\n" + "="*40)
    print(f"知识库构建完成！成功灌入 {success_count} 条规则。")
    print("现在你可以刷新前端页面，在【企业业务知识库】中查看它们了。")
    print("="*40)

if __name__ == "__main__":
    import_rules()