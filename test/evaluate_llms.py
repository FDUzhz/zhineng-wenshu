import json
import os
import time
import requests
import pandas as pd

# ==================== 评测配置区 ====================
API_BASE = "http://127.0.0.1:8080" # 后端实际地址
ACCESS_TOKEN = os.getenv("EVAL_AUTH_TOKEN", "").strip()

# 配置需要参与评测的大模型字典 { "报告中展示的名称": "数据库中真实的 llm_id" }
# 可以通过在前端查看请求，或者查 saas_production.db 里的 settings 字段获取 ID
LLM_MODELS = {
    "DeepSeek-Chat": "llm_1775979400938",
    "DeepSeek-Reasoner": "llm_1775979383850",
    "GLM-5": "llm_1775980144343",
    "MiniMax-M2.7": "llm_1775899469161",
    "Qwen3-Max": "llm_1775873591009"
}

# 自动补充/更新用于评测的新模型配置（会写入后端租户 system_settings.saved_llms）
AUTO_REGISTER_LLMS = [
    {
        "id": "llm_qwen3_6_plus_test",
        "name": "Qwen3.6-Plus",
        "model": "qwen3.6-plus",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_key": os.getenv("DASHSCOPE_API_KEY", "")
    }
] if os.getenv("DASHSCOPE_API_KEY") else []
# ====================================================

def ensure_test_llms(headers):
    """确保评测脚本依赖的大模型已写入当前租户配置。"""
    try:
        res = requests.get(f"{API_BASE}/api/system_settings", headers=headers, timeout=20)
        if res.status_code != 200:
            print(f"⚠️ 获取 system_settings 失败: HTTP {res.status_code}，将跳过自动补充模型")
            return

        settings = res.json() if isinstance(res.json(), dict) else {}
        saved_llms = list(settings.get("saved_llms", []))
        default_llm_id = settings.get("default_llm_id", "")

        changed = False
        for target in AUTO_REGISTER_LLMS:
            existed = next((x for x in saved_llms if x.get("id") == target["id"]), None)
            if existed:
                # 保持 id 不变，更新其他核心字段，避免旧配置污染评测
                for k in ("name", "model", "base_url", "api_key"):
                    if existed.get(k) != target[k]:
                        existed[k] = target[k]
                        changed = True
            else:
                saved_llms.append(target.copy())
                changed = True

            # 无论是否更新，都将模型纳入本次评测列表
            LLM_MODELS[target["name"]] = target["id"]

        if not default_llm_id and saved_llms:
            default_llm_id = saved_llms[0].get("id", "")
            changed = True

        if changed:
            payload = {
                "saved_llms": saved_llms,
                "default_llm_id": default_llm_id
            }
            save_res = requests.post(f"{API_BASE}/api/system_settings", json=payload, headers=headers, timeout=30)
            if save_res.status_code == 200:
                print("✅ 已自动写入评测模型配置（包含 Qwen3.6-Plus）")
            else:
                print(f"⚠️ 写入评测模型配置失败: HTTP {save_res.status_code}")
    except Exception as e:
        print(f"⚠️ 自动补充评测模型失败: {e}")

def run_evaluation():
    try:
        with open('./test_cases.json', 'r', encoding='utf-8') as f:
            test_cases = json.load(f)
    except FileNotFoundError:
        print("找不到 test_cases.json，请先运行 extract_md.py")
        return

    if not ACCESS_TOKEN:
        raise SystemExit("请设置 EVAL_AUTH_TOKEN 后再运行评测。")

    token = ACCESS_TOKEN if ACCESS_TOKEN.lower().startswith("bearer ") else f"Bearer {ACCESS_TOKEN}"
    headers = {"Authorization": token}
    ensure_test_llms(headers)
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