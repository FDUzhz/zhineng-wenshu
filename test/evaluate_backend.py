import json
import requests
import pandas as pd
from tqdm import tqdm
import time
import random
import os

# ================= 配置区域 =================
BASE_URL = "http://localhost:8080"
TEST_CASES_PATH = "./evaluation_test_cases.json"
TRAIN_CASES_PATH = "./evaluation_train_cases.json"
OUTPUT_EXCEL = "./evaluation_report.xlsx"

DB_ID = "mysql: fengling20191112"
LLM_ID = ""           
USERNAME = "admin42"
TENANT_ID = "42"

HEADERS = {
    "Authorization": "Bearer REDACTED_CREDENTIAL" 
}
# ============================================

def clear_sql_knowledge_base():
    print("🧹 正在清空数据库中的 SQL 经验库...")
    try:
        res = requests.get(f"{BASE_URL}/api/training", headers=HEADERS)
        if res.status_code == 200:
            data = res.json()
            sql_items = [item for item in data if item.get('training_data_type') == 'sql']
            for item in tqdm(sql_items, desc="清理历史数据"):
                requests.delete(f"{BASE_URL}/api/training/{item['id']}", headers=HEADERS)
    except Exception as e:
        print(f"清理经验库失败: {e}")

def inject_sql_knowledge(pairs):
    print(f"💉 正在向经验库注入 {len(pairs)} 条数据...")
    for pair in tqdm(pairs, desc="注入数据"):
        payload = {"question": pair["question"], "sql": pair["sql"]}
        requests.post(f"{BASE_URL}/api/training", json=payload, headers=HEADERS)
    time.sleep(2)

def format_data_for_excel(data, is_error=False):
    """将数据安全地转化为字符串，防超长截断"""
    if is_error:
        return f"❌ 报错/异常:\n{data}"
    if data is None:
        return "⚠️ 未返回数据"
    if not data:
        return "[] (空数据)"
    try:
        res_str = json.dumps(data, ensure_ascii=False, indent=2)
        if len(res_str) > 30000:
            return res_str[:30000] + "\n\n...[数据过长已截断]..."
        return res_str
    except Exception as e:
        return f"❌ 序列化失败: {e}"

def get_ground_truth_data(sql):
    """运行标准 SQL，获取基准结果数据，捕获任何可能的报错"""
    try:
        res = requests.post(f"{BASE_URL}/api/run_sql", json={"sql": sql}, headers=HEADERS)
        if res.status_code == 200:
            resp_json = res.json()
            if "error" in resp_json and resp_json["error"]:
                 return None, format_data_for_excel(resp_json["error"], is_error=True)
            return format_data_for_excel(resp_json.get("data", [])), None
        else:
            return None, format_data_for_excel(f"HTTP {res.status_code}: {res.text}", is_error=True)
    except Exception as e:
        return None, format_data_for_excel(str(e), is_error=True)

def run_evaluation_batch(test_cases, stage_name):
    """执行批次评估，收集所有结果、报错、召回规则与经验"""
    results = []
    
    for case in tqdm(test_cases, desc=f"评估 [{stage_name}]"):
        question = case.get("question")
        standard_sql = case.get("sql")
        
        # 1. 跑标准 SQL
        gt_data_str, gt_err = get_ground_truth_data(standard_sql)
        final_gt_str = gt_err if gt_err else gt_data_str
        
        # 2. 请求 AI 生成并执行
        payload = {
            "query": question,
            "db_id": DB_ID,
            "history": [],
            "llm_id": LLM_ID,
            "username": USERNAME,
            "tenant_id": TENANT_ID,
            "force_refresh": True # 绕过精确缓存，测真实水平
        }

        generated_sql = ""
        final_ai_str = ""
        exp_str = ""
        rules_str = ""
        elapsed = 0

        try:
            start_time = time.time()
            response = requests.post(f"{BASE_URL}/api/ask", json=payload, headers=HEADERS)
            elapsed = time.time() - start_time
            
            if response.status_code == 200:
                data = response.json()
                generated_sql = data.get("sql", "无 SQL 输出")
                
                # 检查大模型是否抛出 error 暗号
                if "error" in data and data["error"]:
                     final_ai_str = format_data_for_excel(data["error"], is_error=True)
                else:
                     final_ai_str = format_data_for_excel(data.get("data", []))
                
                # ==========================================
                # 🚀 提取召回的经验 (SQL)
                experiences = data.get("matched_experiences", [])
                exp_str = "".join([f"Q: {e.get('question')}\n" for e in experiences[:2]]) if experiences else "未召回 SQL"

                # 🚀 提取召回的业务规则 (Markdown Text)
                rules = data.get("matched_rules", [])
                # 提取前 3 条命中的规则，拼接到一起展示在 Excel 中
                rules_str = "\n".join(rules[:3]) if rules else "未召回业务规则"
                # ==========================================

            else:
                final_ai_str = format_data_for_excel(f"HTTP {response.status_code}: {response.text}", is_error=True)
                
        except Exception as e:
            final_ai_str = format_data_for_excel(str(e), is_error=True)
            
        results.append({
            "实验阶段": stage_name,
            "提问": question,
            "标准 SQL": standard_sql,
            "AI 生成 SQL": generated_sql,
            "标准查询结果": final_gt_str,
            "AI 查询结果": final_ai_str,
            "命中业务规则 (Top 3)": rules_str,    # <--- 新增列：业务字典召回
            "召回的经验库 (SQL)": exp_str,      # <--- 原列：SQL 题库召回
            "耗时(s)": round(elapsed, 2)
        })
            
    return results

def run_full_ablation_study():
    try:
        with open(TEST_CASES_PATH, 'r', encoding='utf-8') as f:
            test_cases = json.load(f)
        with open(TRAIN_CASES_PATH, 'r', encoding='utf-8') as f:
            train_cases = json.load(f)
    except Exception as e:
        print(f"❌ 读取数据集失败: {e}")
        return

    print(f"🚀 启动无损数据收集 | 测试集: {len(test_cases)}条 | 训练集: {len(train_cases)}条\n")
    
    half_idx = int(len(train_cases) * 0.5)
    train_50 = train_cases[:half_idx]
    train_100 = train_cases[half_idx:] 
    
    seen_test_cases = random.sample(train_cases, min(5, len(train_cases)))

    all_results = []

    print("========== 阶段 1/3: 0% 经验库 ==========")
    clear_sql_knowledge_base()
    all_results.extend(run_evaluation_batch(test_cases, "0%_未知题"))

    print("========== 阶段 2/3: 50% 经验库 ==========")
    inject_sql_knowledge(train_50)
    all_results.extend(run_evaluation_batch(test_cases, "50%_未知题"))

    print("========== 阶段 3/3: 100% 经验库 ==========")
    inject_sql_knowledge(train_100)
    all_results.extend(run_evaluation_batch(test_cases, "100%_未知题"))

    print("========== 附加阶段: 经验库原题抽查 ==========")
    all_results.extend(run_evaluation_batch(seen_test_cases, "100%_已知题(服从性测试)"))

    print(f"📊 正在生成最终数据报告: {OUTPUT_EXCEL}")
    df = pd.DataFrame(all_results)
    with pd.ExcelWriter(OUTPUT_EXCEL, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='详细对比数据')
        worksheet = writer.sheets['详细对比数据']
        
        # 自适应调整列宽，让多出来的业务规则列更好阅读
        worksheet.column_dimensions['C'].width = 30  # 标准SQL
        worksheet.column_dimensions['D'].width = 30  # AI SQL
        worksheet.column_dimensions['E'].width = 40  # 标准结果
        worksheet.column_dimensions['F'].width = 40  # AI结果
        worksheet.column_dimensions['G'].width = 50  # 命中业务规则 (重点加宽)
        worksheet.column_dimensions['H'].width = 30  # 召回经验库

    print("🎉 跑批完成！现在你的 Excel 里不仅有错题诊断，还能看到每一次 RAG 的详细召回内容了！")

if __name__ == "__main__":
    run_full_ablation_study()