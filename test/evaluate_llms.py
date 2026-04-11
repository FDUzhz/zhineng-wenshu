import json
import time
import requests
import pandas as pd

# ==================== 评测配置区 ====================
API_BASE = "http://127.0.0.1:8080" # 后端实际地址
ACCESS_TOKEN = "REDACTED_CREDENTIAL"

# 配置需要参与评测的大模型字典 { "报告中展示的名称": "数据库中真实的 llm_id" }
# 可以通过在前端查看请求，或者查 saas_production.db 里的 settings 字段获取 ID
LLM_MODELS = {
    "DeepSeek-Chat": "llm_1775979400938",
    "DeepSeek-Reasoner": "llm_1775979383850",
    "GLM-5": "llm_1775980144343",
    "MiniMax-M2.7": "llm_1775899469161",
    "Qwen3-Max": "llm_1775873591009"
}
# ====================================================

def run_evaluation():
    try:
        with open('./test_cases.json', 'r', encoding='utf-8') as f:
            test_cases = json.load(f)
    except FileNotFoundError:
        print("找不到 test_cases.json，请先运行 extract_md.py")
        return

    headers = {"Authorization": f"Bearer {ACCESS_TOKEN}"}
    results = []

    output_filename = f"./report/LLM_SQL_Evaluation_Report_{int(time.time())}.xlsx"

    active_db = "未知数据库"
    try:
        status_res = requests.get(f"{API_BASE}/api/status", headers=headers, timeout=10)
        if status_res.status_code == 200:
            active_db = status_res.json().get("active_db", "未知数据库")
    except Exception as e:
        print(f"⚠️ 无法获取当前数据库状态: {e}")

    print(f"开始执行多模型评测任务...")
    print(f"当前目标数据库: 【{active_db}】")
    print(f"总指标数: {len(test_cases)} | 参评模型数: {len(LLM_MODELS)}\n")

    for index, case in enumerate(test_cases, 1):
        metric_id = case['metric_id']
        metric_name = case['metric_name']
        question = case['question']
        ref_sql = case['reference_sql']
        
        print(f"[{index}/{len(test_cases)}] 正在评测: {metric_id} {metric_name} ...")
        
        # 基础数据行
        row_data = {
            "指标ID": metric_id,
            "指标名称": metric_name,
            "目标数据库": active_db,
            "测试提问": question,
            "参考标准 SQL": ref_sql
        }

        # 遍历所有模型进行提问
        for model_name, llm_id in LLM_MODELS.items():
            print(f"    -> {model_name}...", end="", flush=True)
            payload = {"query": question, "llm_id": llm_id, "history": []}
            
            start_time = time.time()
            try:
                response = requests.post(f"{API_BASE}/api/ask", json=payload, headers=headers, timeout=120)
                cost_time = time.time() - start_time
                
                if response.status_code == 200:
                    res_data = response.json()
                    row_data[f"{model_name}_生成的SQL"] = res_data.get('sql') or res_data.get('message') or '无SQL'
                    
                    # 提取数据并防爆格
                    query_data = res_data.get('data', [])
                    if isinstance(query_data, list) and len(query_data) > 0:
                        row_data[f"{model_name}_查询结果"] = f"共 {len(query_data)} 条。\n预览: {json.dumps(query_data[:2], ensure_ascii=False)}"
                    else:
                        row_data[f"{model_name}_查询结果"] = "[] (空)"
                        
                    row_data[f"{model_name}_耗时(s)"] = round(cost_time, 2)
                    print(f" ✓ ({round(cost_time, 2)}s, 查出 {len(query_data)} 条)")
                else:
                    row_data[f"{model_name}_生成的SQL"] = "API_ERROR"
                    row_data[f"{model_name}_查询结果"] = f"HTTP {response.status_code}"
                    row_data[f"{model_name}_耗时(s)"] = -1
                    print(f" ✖ (HTTP {response.status_code})")
            except Exception as e:
                row_data[f"{model_name}_生成的SQL"] = "EXCEPTION"
                row_data[f"{model_name}_查询结果"] = f"异常: {str(e)}"
                row_data[f"{model_name}_耗时(s)"] = -1
                print(" ✖ (异常/超时)")
                
            time.sleep(1.5) # 限流保护

        # 每测完一道题立刻保存到 Excel
        results.append(row_data)
        df = pd.DataFrame(results)
        df.to_excel(output_filename, index=False)
        print(f"当前进度已实时保存至 {output_filename}")
        print("-" * 50)

    print(f"\n评测全部完成！最终报告: {output_filename}")

if __name__ == "__main__":
    run_evaluation()