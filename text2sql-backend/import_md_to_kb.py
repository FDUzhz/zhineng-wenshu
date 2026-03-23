"""
用于将afe-fengling-all-views.md中的说明转换成系统可学习的业务规则
"""
import re
import os
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME

# ================= 配置区域 =================
# 1. Markdown 文件路径
FILE_NAME = 'afe-fengling-all-views.md'
MD_FILE_DIR = "./experience" 
MD_FILE_PATH = os.path.join(MD_FILE_DIR, FILE_NAME)

# 2. 目标数据库的 ChromaDB 物理隔离仓路径
VECTOR_DB_PATH = os.path.join("./data", "chroma_db_mysql_fengling20191112")
# ============================================

def process_and_train():
    if not os.path.exists(MD_FILE_PATH):
        print(f"找不到文件: {MD_FILE_PATH}")
        return

    print(f"正在加载 Vanna 向量库: {VECTOR_DB_PATH} ...")
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})

    with open(MD_FILE_PATH, 'r', encoding='utf-8') as f:
        content = f.read()

    # 正则捕获
    # 解释：
    # 1. `(### \s*\d+\.\d+.*?)`：匹配以 "### 1.1" 开头的块，.*? 采用非贪婪模式提取正文
    # 2. `(?=\n\s*---|\n\s*## |\n\s*### |\Z)`：关键断言！只要碰到横线 "---"、大标题 "## "、下一个视图 "### " 或文件结尾，就立刻停止捕获！完美切断尾巴！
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
            # 将 Markdown 块打入 ChromaDB
            vn.train(documentation=chunk)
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