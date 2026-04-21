import json
import requests
import pandas as pd
from tqdm import tqdm
import time

# ================= 配置区域 =================
API_ENDPOINT = "http://localhost:8080/api/ask"
TEST_CASES_PATH = "./evaluation_test_cases.json"
OUTPUT_EXCEL = "./evaluation_report.xlsx"

# 模拟登录或指定当前用户信息
USER_CREDENTIALS = {
    "username": "admin42",
    "tenant_id": "42"
}
# 如果你的接口有 Token 校验，请在此处设置
HEADERS = {
    "Authorization": "Bearer REDACTED_CREDENTIAL" # 如果没有开启鉴权则可忽略
}
# ============================================

def run_evaluation():
    # 1. 加载测试用例
    try:
        with open(TEST_CASES_PATH, 'r', encoding='utf-8') as f:
            test_cases = json.load(f)
    except FileNotFoundError:
        print(f"❌ 找不到测试用例文件: {TEST_CASES_PATH}")
        return

    results = []
    print(f"🚀 开始执行自动化评估，总计 {len(test_cases)} 个用例...")

    # 2. 遍历测试用例
    for case in tqdm(test_cases):
        question = case.get("question")
        standard_sql = case.get("sql")
        
        payload = {
            "query": question,
            "db_id": "mysql: fengling20191112", # 填入你抓包到的实际 db_id
            "history": [],
            "llm_id": "llm_1776392642130",      # 可以用抓包里的 ID，如果传空串 "" 后端会自动用默认大模型
            "username": "admin42",              # 必须与你测试的管理员账号一致
            "tenant_id": "42",                  # 【极度重要】触发 CustomerId = 42 隔离红线的关键
            "force_refresh": True               # 【测试专用】必须为 True，强制绕过直接返回的缓存
        }

        try:
            start_time = time.time()
            response = requests.post(API_ENDPOINT, json=payload, headers=HEADERS)
            elapsed = time.time() - start_time
            
            if response.status_code == 200:
                data = response.json()
                
                # 提取返回内容
                generated_sql = data.get("sql", "N/A")
                message = data.get("message", "")
                
                # 提取召回的业务规则 (Documentation)
                rules = data.get("matched_rules", [])
                rules_str = "\n---\n".join([str(r) for r in rules]) if rules else "未召回"
                
                # 提取召回的经验库 SQL (SQL Pairs)
                experiences = data.get("matched_experiences", [])
                exp_str = ""
                if experiences:
                    for exp in experiences[:2]: # 取前两条
                        exp_str += f"问题: {exp.get('question')}\nSQL: {exp.get('sql')}\n\n"
                else:
                    exp_str = "未召回"

                results.append({
                    "提问": question,
                    "标准 SQL (参考)": standard_sql,
                    "大模型输出 SQL": generated_sql,
                    "是否完全一致": "是" if generated_sql.strip() == standard_sql.strip() else "否",
                    "AI 回答": message,
                    "召回的业务规则": rules_str,
                    "召回的经验库 SQL": exp_str,
                    "响应耗时(s)": round(elapsed, 2),
                    "Token消耗": data.get("real_usage", 0)
                })
            else:
                print(f"\n❌ 请求失败: {question}, 状态码: {response.status_code}")
                
        except Exception as e:
            print(f"\n❌ 执行异常: {question}, 错误: {e}")

    # 3. 导出到 Excel
    print(f"\n📊 正在整理数据并导出到 {OUTPUT_EXCEL}...")
    df = pd.DataFrame(results)
    
    # 使用 ExcelWriter 可以设置列宽，方便查看
    with pd.ExcelWriter(OUTPUT_EXCEL, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='评估报告')
        worksheet = writer.sheets['评估报告']
        # 设置基础列宽
        for col in worksheet.columns:
            column = col[0].column_letter
            worksheet.column_dimensions[column].width = 40

    print("🎉 评估完成！请查看报告。")

if __name__ == "__main__":
    run_evaluation()