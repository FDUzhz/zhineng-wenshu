"""
用于将afe-fengling-all-views.md中的说明转换成系统可学习的业务规则
"""
import re
import os
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME, DATA_DIR

# ================= 配置区域 =================
# 1. 租户与数据库信息 (适配最新的多租户隔离架构)
TENANT_ID = "default_tenant"  # 默认体验租户账号
DB_TYPE = "mysql"             # 数据库类型
DB_NAME = "fengling20191112"            # 你的目标数据库名

# 2. Markdown 文件路径
FILE_NAME = 'afe-fengling-all-views.md'
MD_FILE_DIR = "./experience" 
MD_FILE_PATH = os.path.join(MD_FILE_DIR, FILE_NAME)

# 3. 动态拼接真实的 ChromaDB 物理隔离仓路径
# 格式: chroma_db_default_tenant_mysql_fl2019
SAFE_DB_NAME = f"{DB_TYPE}_{DB_NAME}".replace(".", "_").replace("-", "_")
VECTOR_DB_PATH = os.path.join(DATA_DIR, f"chroma_db_{TENANT_ID}_{SAFE_DB_NAME}")
# ============================================

def process_and_train():
    if not os.path.exists(MD_FILE_PATH):
        print(f"找不到文件: {MD_FILE_PATH}")
        return

    print(f"正在加载 Vanna 向量库: {VECTOR_DB_PATH} ...")
    # 必须带上 dialect 参数，否则 Vanna 底层可能会报错
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'dialect': DB_TYPE, 'path': VECTOR_DB_PATH})

    with open(MD_FILE_PATH, 'r', encoding='utf-8') as f:
        content = f.read()

    # 正则捕获
    pattern = re.compile(r'(### \s*\d+\.\d+.*?(?=\n\s*---|\n\s*## |\n\s*### |\Z))', re.DOTALL | re.MULTILINE)
    
    chunks = pattern.findall(content)

    success_count = 0
    skip_count = 0

    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
            
        title_line = chunk.split('\n')[0] # 例如: ### 1.1 视图中文名 (v_afe_excellent_store)
        
        # 跳过第八章（8.1, 8.2, 8.3...）未补全的视图
        if re.match(r'^###\s*8\.', chunk):
            print(f"[拦截跳过] 发现未补全章节，忽略: {title_line}")
            skip_count += 1
            continue

        print(f"正在灌入知识: {title_line} ...")
        
        try:
            # 加上 [GLOBAL] 前缀！这样后端的 chat.py 才能跨越隔离机制，读取到这些全局业务规则
            global_chunk = f"[GLOBAL]\n{chunk}"
            
            # 将 Markdown 块打入 ChromaDB
            vn.train(documentation=global_chunk)
            success_count += 1
        except Exception as e:
            print(f"灌入失败 {title_line}: {e}")

    print("\n" + "="*40)
    print(f"知识库构建完成！")
    print(f"成功提取并独立打入: {success_count} 个视图规则")
    print(f"自动拦截忽略: {skip_count} 个未补全视图")
    print("="*40)

if __name__ == "__main__":
    print("++++++++++++++++++++++++++++++++++++++")
    process_and_train()