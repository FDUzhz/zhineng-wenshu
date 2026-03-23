'''
用于测试发送给大模型的表结构是否会随问题变化

当用户输入问题后，Vanna首先调用大模型的Embedding模型，将问题转换成高维向量，
随后与表结构（DDL）、业务规则（Documentation）、历史SQL（SQL Pairs）进行相似度计算。
将最相关的10条（默认为10，可配置）记录召回拼接入Prompt中发送给大模型
'''

import os
from core.vanna_custom import CustomizedVanna
from core.config import DEFAULT_MODEL_NAME

# ================= 配置区域 =================
VECTOR_DB_PATH = os.path.join("./data", "chroma_db_mysql_fengling20191112")
# ============================================

def compare_recall_results(question1, question2):
    print(f"正在加载向量库: {VECTOR_DB_PATH} ...\n")
    vn = CustomizedVanna(config={'model': DEFAULT_MODEL_NAME, 'path': VECTOR_DB_PATH})

    print(f"问题 1: {question1}")
    print(f"问题 2: {question2}\n")

    # === 获取问题 1 的召回结果 ===
    ddl_1 = vn.get_related_ddl(question=question1) or []
    doc_1 = vn.get_related_documentation(question=question1) or []
    sql_1 = vn.get_similar_question_sql(question=question1) or []

    # === 获取问题 2 的召回结果 ===
    ddl_2 = vn.get_related_ddl(question=question2) or []
    doc_2 = vn.get_related_documentation(question=question2) or []
    sql_2 = vn.get_similar_question_sql(question=question2) or []

    # === 核心对比逻辑 ===
    print("-" * 40)
    print("召回一致性比对结果：")
    
    # 1. 对比表结构 (DDL)
    ddl_match_content_and_order = (ddl_1 == ddl_2)
    ddl_match_content = (set(ddl_1) == set(ddl_2))
    print(f"表结构 (DDL) 召回一致性")
    print(f"\t内容一致性: {ddl_match_content}")
    print(f"\t内容和顺序一致性: {ddl_match_content_and_order}")
    print('='*50)

    # 2. 对比业务规则 (Documentation)
    doc_match_content_and_order = (doc_1 == doc_2)
    doc_match_content = (set(doc_1) == set(doc_2))
    print(f"业务规则 (Doc) 召回一致性")
    print(f"\t内容一致性: {doc_match_content}")
    print(f"\t内容和顺序一致性: {doc_match_content_and_order}")
    print('='*50)
    
    # 3. 对比历史 SQL 经验 (SQL Pairs)
    sql_match_content_and_order = (sql_1 == sql_2)
    list_1 = [tuple(sorted(d.items())) for d in sql_1]
    list_2 = [tuple(sorted(d.items())) for d in sql_2]
    sql_match_content = (set(list_1) == set(list_2))
    print(f"历史经验 (SQL) 召回一致性")
    print(f"\t内容一致性: {sql_match_content}")
    print(f"\t内容和顺序一致性: {sql_match_content_and_order}")

    print("-" * 40)
    
    # 综合判定
    if ddl_match_content and doc_match_content and sql_match_content:
        print("结论：两个问题的底层召回上下文【内容完全一致】。")
    else:
        print("结论：两个问题的底层召回上下文【内容存在差异】。")

    if ddl_match_content_and_order and doc_match_content_and_order and sql_match_content_and_order:
        print("结论：两个问题的底层召回上下文【内容和顺序都完全一致】。")
    else:
        print("结论：两个问题的底层召回上下文【内容和顺序存在差异】。")

if __name__ == "__main__":

    q1 = "追踪不同分销商下的积分发放情况"
    q2 = "给出近3个月的会员新增情况发放情况"
    
    # 测试发送给大模型的表结构是否会随问题变化
    compare_recall_results(q1, q2)