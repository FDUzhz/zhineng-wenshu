import requests
import json
import time

API_BASE = "http://127.0.0.1:8080" # 请替换为真实的后端地址
TOKEN = "REDACTED_CREDENTIAL" # 请替换为真实的登录Token

def run_performance_test():
    with open('test_queries.json', 'r', encoding='utf-8') as f:
        test_cases = json.load(f)

    results = []
    headers = {"Authorization": f"Bearer {TOKEN}"}

    print(f"开始执行自动化测试，共 {len(test_cases)} 个用例...")
    
    for case in test_cases:
        query = case['query']
        payload = {
            "query": query,
            "history": [],
            "force_refresh": True # 强制刷新以跳过 L1 缓存，测试 LLM 真实水平
        }
        
        start_time = time.time()
        try:
            response = requests.post(f"{API_BASE}/api/ask", json=payload, headers=headers, timeout=60)
            elapsed = time.time() - start_time
            
            data = response.json()
            success = "sql" in data and data["sql"] is not None
            
            results.append({
                "query": query,
                "status": "PASS" if success else "FAIL",
                "time": f"{elapsed:.2f}s",
                "actual_sql": data.get("sql", "N/A"),
                "message": data.get("message", "")
            })
            print(f"[{results[-1]['status']}] {query} ({results[-1]['time']})")
            
        except Exception as e:
            print(f"[ERROR] {query} 请求异常: {str(e)}")

    # 输出统计
    passed = len([r for r in results if r['status'] == 'PASS'])
    print(f"\n测试完成！通过率: {passed}/{len(test_cases)} ({(passed/len(test_cases))*100:.1f}%)")
    
    with open('test_results_log.json', 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    run_performance_test()