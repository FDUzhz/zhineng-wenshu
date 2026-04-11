import re
import json
import os

# 需要提取的 markdown 文件
MD_FILES = [
    './experience/小蜂助手_平台指标定义_RAG版_v4_1.md',
    './experience/database-schema-ai-prompt.md',
    './experience/database-schema-for-ai-v2.md'
]

def analyze_and_inject_time(question, sql):
    """如果参考SQL里有时间范围，就给问题追加时间限定"""
    sql_upper = sql.upper()
    if "BETWEEN" in sql_upper or "DATE_SUB" in sql_upper or "DATE_ADD" in sql_upper:
        return f"{question}（请限定在近一个月）"
    return question

def extract_from_files():
    rules = []
    test_cases = []
    
    for file_path in MD_FILES:
        if not os.path.exists(file_path):
            print(f"文件不存在跳过: {file_path}")
            continue
            
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()

        print(f"正在解析: {file_path}")

        # ========================================================
        # [测试用例提取] 模式 1：指标定义 M-001 格式
        # ========================================================
        metric_blocks = re.findall(r'(### [A-Z]-\d+.*?)(?=\n### [A-Z]-\d+|\n## |\Z)', content, re.DOTALL)
        for block in metric_blocks:
            name_match = re.search(r'### ([A-Z]-\d+)\s*·\s*(.*)', block)
            if not name_match: continue
            metric_id, metric_name = name_match.group(1).strip(), name_match.group(2).strip()
            
            alias_match = re.search(r'\*\*别名\*\*:\s*(.*?)\n', block)
            aliases = alias_match.group(1).strip() if alias_match else ""
            
            def_match = re.search(r'\*\*定义\*\*:\s*(.*?)(?=\n\*\*|\n\n)', block, re.DOTALL)
            definition = def_match.group(1).strip().replace('\n', '') if def_match else ""
            
            # 【提取入 RAG】
            if definition:
                rule_content = definition + (f" （别名：{aliases}）" if aliases else "")
                rules.append({"rule_name": f"【{metric_name}】定义与口径", "rule_content": rule_content})

            # 【提取测试用例】
            calc_block = re.search(r'\*\*计算公式\*\*:\s*```sql\n(.*?)\n```', block, re.DOTALL)
            if calc_block:
                sql = calc_block.group(1).strip()
                base_question = f"请帮我查询当前的{metric_name}。"
                final_question = analyze_and_inject_time(base_question, sql)
                test_cases.append({"metric_id": metric_id, "metric_name": metric_name, "question": final_question, "reference_sql": sql})

        # ========================================================
        # [测试用例提取] 模式 2：查询范例 6.1 格式
        # ========================================================
        example_blocks = re.findall(r'(### \d+\.\d+\s+查询.*?)(?=\n### \d+\.\d+|\n## |\Z)', content, re.DOTALL)
        for block in example_blocks:
            lines = block.strip().split('\n')
            title = lines[0].replace('###', '').strip()
            metric_name = title.split(' ', 1)[-1] if ' ' in title else title
            
            sql_match = re.search(r'```sql\n(.*?)\n```', block, re.DOTALL)
            if sql_match:
                sql = sql_match.group(1).strip()
                clean_sql = "\n".join([line for line in sql.split('\n') if not line.strip().startswith('--')])
                base_question = f"请帮我{metric_name}。"
                final_question = analyze_and_inject_time(base_question, clean_sql)
                test_cases.append({"metric_id": title.split(' ')[0], "metric_name": metric_name, "question": final_question, "reference_sql": clean_sql})

        # ========================================================
        # [RAG 规则提取]
        # ========================================================
        
        # 表级关键规则 (例如：mka_integraldetails 的 PointType)
        table_rule_blocks = re.findall(r'### \d+\.\d+\s+`?([a-zA-Z0-9_]+)`?\s*(.*?)\n.*?关键规则：\n(.*?)(?=\n---|\n###|\Z)', content, re.DOTALL)
        for t_name, t_desc, t_rules in table_rule_blocks:
            clean_rules = t_rules.strip()
            if clean_rules:
                rules.append({"rule_name": f"【数据表规则】{t_name} ({t_desc.strip()})", "rule_content": clean_rules})

        # 数据字典与状态码枚举 (例如：订单状态、积分类型)
        dict_blocks = re.findall(r'\*\*([^*-]+?)\*\*:\n((?:-\s+.*?\n)+)', content)
        for dict_name, dict_items in dict_blocks:
            rules.append({"rule_name": f"【数据字典/枚举状态】{dict_name.strip()}", "rule_content": dict_items.strip()})

        # 业务实体映射关系
        if "业务实体映射" in content:
            mapping_match = re.search(r'## 3\. 业务实体映射\n(.*?)---', content, re.DOTALL)
            if mapping_match:
                rules.append({"rule_name": "【全局架构】核心业务实体到数据表的映射关系", "rule_content": mapping_match.group(1).strip()})

        # 高危易错业务逻辑 (硬编码探测)
        if "首购识别逻辑" in content:
            firstbuy_match = re.search(r'### 3\.1 首购识别逻辑\n(.*?)---', content, re.DOTALL)
            if firstbuy_match:
                rules.append({"rule_name": "【业务口径】首购的定义与识别数据源", "rule_content": firstbuy_match.group(1).strip()})

        if "ParticipantId 含义说明" in content:
            participant_match = re.search(r'\*\*⚠️ 重要: ParticipantId 含义说明\*\*:\n(.*?)(?=\n\*\*|\n\n---)', content, re.DOTALL)
            if participant_match:
                rules.append({"rule_name": "【高危字段解释】ParticipantId 的多态含义映射", "rule_content": participant_match.group(1).strip()})
        
        if "返利记录处理规则" in content:
            rebate_match = re.search(r'\*\*⚠️ 重要: 返利记录处理规则\*\*:\n(.*?)(?=\n\*\*|\n\n---)', content, re.DOTALL)
            if rebate_match:
                rules.append({"rule_name": "【核心业务红线】活动返利记录的过滤与处理规则", "rule_content": rebate_match.group(1).strip()})


    # ========================================================
    # 后期处理：去重与安全编号
    # ========================================================
    
    # 1. 规则去重（基于 rule_name，防止多文档重复提起）
    unique_rules_dict = {r["rule_name"]: r for r in rules}
    rules = list(unique_rules_dict.values())

    # 2. 测试用例编号去重（同名累加后缀）
    id_tracker = {}
    unique_tests = []
    for t in test_cases:
        original_id = t['metric_id']
        if original_id not in id_tracker:
            id_tracker[original_id] = 1
        else:
            id_tracker[original_id] += 1
            t['metric_id'] = f"{original_id}.{id_tracker[original_id] - 1}"
        unique_tests.append(t)

    with open('business_rules.json', 'w', encoding='utf-8') as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)
    with open('test_cases.json', 'w', encoding='utf-8') as f:
        json.dump(list(unique_tests), f, ensure_ascii=False, indent=2)

    print(f"\n提取完成！")
    print(f"生成 business_rules.json ({len(rules)} 条规则)")
    print(f"生成 test_cases.json ({len(unique_tests)} 个查询用例)")

if __name__ == "__main__":
    extract_from_files()