"""Lightweight conversation-context gate for follow-up questions."""

import json
import re


def compact_history_for_context_gate(history: list, max_turns: int = 4, include_sql: bool = False) -> str:
    """Build bounded, business-facing context for query rewriting.

    Keep the original user wording, the previously resolved standalone
    question and a business summary of executed SQL.  The default compact
    context only exposes whether SQL exists.  Raw SQL is included solely when
    a caller has already decided that the current turn is an SQL-repair turn.
    """
    if not history:
        return ""

    turn_items = []
    current_turn = []
    for m in history:
        role = m.get("role", "")
        if role == "user":
            if current_turn:
                turn_items.append(current_turn)
            current_turn = []
            content = str(m.get("content", "")).strip()
            if content:
                current_turn.append(f"用户: {content[:160]}")
        elif role == "system":
            standalone_question = str(m.get("standalone_question", "")).strip()
            query_summary = str(m.get("query_summary", "")).strip()
            logic_plan = m.get("logic_plan") if isinstance(m.get("logic_plan"), dict) else {}
            if not standalone_question:
                standalone_question = str(logic_plan.get("question", "")).strip()
            if not query_summary:
                query_summary = str(logic_plan.get("summary", "")).strip()
                steps = logic_plan.get("steps") if isinstance(logic_plan.get("steps"), list) else []
                if steps:
                    step_text = "；".join(
                        f"{item.get('label', '')}：{item.get('detail', '')}"
                        for item in steps[:4] if isinstance(item, dict)
                    )
                    query_summary = f"{query_summary}；{step_text}".strip("；")
            if not query_summary:
                # Sessions created before structured summaries were added can
                # still contribute a short answer-level business description.
                query_summary = str(m.get("message") or m.get("content") or "").strip()
            if standalone_question:
                current_turn.append(f"独立化问题: {standalone_question[:240]}")
            if query_summary:
                current_turn.append(f"已执行查询的业务摘要: {query_summary[:320]}")
            raw_sql = str(m.get("sql") or "").strip()
            if raw_sql:
                current_turn.append("已生成SQL: 是")
                if include_sql:
                    current_turn.append(f"已生成SQL内容:\n{raw_sql[:6000]}")
    if current_turn:
        turn_items.append(current_turn)

    items = []
    for turn in turn_items[-max_turns:]:
        items.extend(turn)
    return "\n".join(items)


def get_latest_successful_sql_context(history: list) -> dict | None:
    """Return the latest successfully completed SQL turn for a follow-up.

    The frontend already returns the structured assistant/system message.  We
    deliberately extract only the latest SQL-bearing turn.  Messages carrying
    an execution error are excluded so a failed candidate is never promoted to
    conversational memory.
    """
    if not history:
        return None

    latest_user_question = ""
    candidates = []
    for message in history:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if role == "user":
            latest_user_question = str(message.get("content") or "").strip()
            continue
        if role != "system":
            continue
        sql = str(message.get("sql") or "").strip()
        if not sql or message.get("error") or message.get("is_pseudo_sql"):
            continue
        candidates.append({
            "question": str(
                message.get("standalone_question") or latest_user_question
            ).strip()[:500],
            # Bound the optional follow-up context independently from chat
            # history so a pathological old query cannot dominate the prompt.
            "sql": sql[:8000],
            "message_id": str(message.get("id") or ""),
        })
    return candidates[-1] if candidates else None


def _result_digest_for_message(m: dict, max_samples: int = 3) -> str:
    """Build a compact digest of a system message's returned result data.

    The digest is what lets the resolver decide a follow-up only needs the
    already-returned data (e.g. "对上面的结果求占比"), without needing to
    guess from raw SQL or from vague summaries.
    """
    if not isinstance(m, dict):
        return ""
    rows = m.get("data")
    if not isinstance(rows, list):
        rows = m.get("data_preview")
    if not isinstance(rows, list):
        rows = []
    evidence = m.get("evidence_summary") if isinstance(m.get("evidence_summary"), dict) else {}
    verification = m.get("verification") if isinstance(m.get("verification"), dict) else {}
    truncated = bool(evidence.get("is_truncated") or verification.get("is_truncated"))
    row_count = len(rows)
    raw_count = evidence.get("row_count")
    if isinstance(raw_count, (int, float)) and not isinstance(raw_count, bool):
        row_count = int(raw_count)
    columns = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
    if not columns and not rows:
        return ""
    digest = f"已返回结果: {row_count} 行"
    if truncated:
        digest += "（达到返回上限，可能被截断）"
    if columns:
        digest += f"，字段: {'、'.join(str(c) for c in columns[:12])}"
    if rows:
        digest += "；示例行: " + json.dumps(rows[:max_samples], ensure_ascii=False, default=str)
    return digest


def build_resolver_context(history: list, max_turns: int = 4) -> str:
    """Build resolver-focused context including per-turn result digests.

    Compared to :func:`compact_history_for_context_gate`, this additionally
    exposes the shape and a few rows of each returned result so the semantic
    resolver can recognize "analyze this result" questions.
    """
    if not history:
        return ""
    turn_items = []
    current_turn = []
    for m in history:
        role = m.get("role", "")
        if role == "user":
            if current_turn:
                turn_items.append(current_turn)
            current_turn = []
            content = str(m.get("content", "")).strip()
            if content:
                current_turn.append(f"用户: {content[:160]}")
        elif role == "system":
            standalone_question = str(m.get("standalone_question", "")).strip()
            query_summary = str(m.get("query_summary", "")).strip()
            logic_plan = m.get("logic_plan") if isinstance(m.get("logic_plan"), dict) else {}
            if not standalone_question:
                standalone_question = str(logic_plan.get("question", "")).strip()
            if not query_summary:
                query_summary = str(logic_plan.get("summary", "")).strip()
            if not query_summary:
                query_summary = str(m.get("message") or m.get("content") or "").strip()
            if standalone_question:
                current_turn.append(f"独立化问题: {standalone_question[:240]}")
            if query_summary:
                current_turn.append(f"已执行查询的业务摘要: {query_summary[:320]}")
            digest = _result_digest_for_message(m)
            if digest:
                current_turn.append(digest)
    if current_turn:
        turn_items.append(current_turn)

    items = []
    for turn in turn_items[-max_turns:]:
        items.extend(turn)
    return "\n".join(items)


def resolve_conversational_query(client, model: str, query: str, context: str) -> dict:
    """Resolve a turn against structured history without keyword routing.

    The result is deliberately limited to a small, auditable contract.  It is
    a query-planning aid, never an authorization or SQL-safety control.

    This resolver classifies ordinary new queries and business follow-ups.
    Whether a question can instead be
    answered from the already-returned data is decided separately by
    :func:`classify_result_answerable`.
    """
    prompt = f"""
你是企业数据问答的上下文消解器。请只依据给定的历史摘要，处理最新问题。

你必须选择一种 action：
- independent：最新问题可独立查询；standalone_question 保留完整问题。
- follow_up：最新问题承接历史；将继承后的完整、可独立检索的问题写入 standalone_question。
- clarify：历史不足、存在多个可能承接的结果，或用户意图仍不完整；提出一个简短澄清问题。

不要生成 SQL；不要杜撰业务字段、指标或筛选条件；不要输出思考过程。
只输出 JSON：
{{
  "action": "independent|follow_up|clarify",
  "standalone_question": "",
  "inherited": ["仅列出实际继承的业务条件"],
  "overridden": ["仅列出本轮覆盖的业务条件"],
  "clarification": ""
}}

【最近有效对话摘要】
{context or '（无）'}

【当前轮问题】
{query}
"""
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
        )
        content = (response.choices[0].message.content or "").strip()
        json_match = re.search(r"\{.*\}", content, re.DOTALL)
        if not json_match:
            raise ValueError("resolver_returned_non_json")
        payload = json.loads(json_match.group())
        action = str(payload.get("action") or "").strip().lower()
        if action not in {"independent", "follow_up", "clarify"}:
            raise ValueError("resolver_returned_invalid_action")
        standalone_question = str(payload.get("standalone_question") or "").strip()
        clarification = str(payload.get("clarification") or "").strip()
        if action != "clarify" and not standalone_question:
            raise ValueError("resolver_returned_empty_question")
        if action == "clarify" and not clarification:
            clarification = "为了准确查询，您希望基于哪一项上轮结果继续分析？"
        return {
            "action": action,
            "standalone_question": standalone_question,
            "inherited": [str(item)[:160] for item in payload.get("inherited", []) if str(item).strip()][:8],
            "overridden": [str(item)[:160] for item in payload.get("overridden", []) if str(item).strip()][:8],
            "clarification": clarification,
            "prompt": prompt,
            "content": content,
            "response": response,
            "fallback": False,
        }
    except Exception as exc:
        return {
            "action": "independent",
            "standalone_question": query,
            "inherited": [],
            "overridden": [],
            "clarification": "",
            "prompt": prompt,
            "content": "",
            "response": None,
            "fallback": True,
            "error": str(exc),
        }


def classify_result_answerable(client, model: str, question: str, context: str) -> dict:
    """Decide whether a follow-up can be answered from the returned result only.

    This is a focused two-value classifier (the 4-way resolver proved too
    unreliable for this job).  It returns whether the previous query's returned
    columns/rows suffice to compute or analyze the answer without new database
    access, plus a loose ``operation`` hint.  Field names are only hints — the
    caller validates them against the real result columns before executing.
    """
    prompt = f"""
你是"上一轮结果是否够用"的判定器。给定上一轮查询结果的结构和示例行，判断新问题是否仅用这些已返回的数据就能直接计算/分析出答案（不需要再访问数据库）。

上一轮结果摘要：
{context or '（无上一轮结果）'}

新问题：
{question}

判定规则：
- answerable=true 的典型情况：对结果做求和/平均/最高/最低/计数/TOP/占比/分组分布/排序，或对结果数据做规律/异常/原因的开放分析；且问题所需字段在"字段:"列表中。
- answerable=false 的典型情况：需要数据库新增数据——新的时间范围（下个月、去年）、新的筛选条件、其他表、或问题提到的字段不在"字段:"列表中；或上一轮根本没有结果数据。
- 注意：即使摘要显示"达到返回上限/可能被截断"，只要所需字段在"字段:"列表中，仍应判定 answerable=true——系统会基于全量结果重算，不会用截断的样本行。

只输出 JSON：
{{
  "answerable": true/false,
  "operation": {{"type": "sum|avg|min|max|count|top|distribution|open_analysis", "field": "", "group_by": "", "k": 10}},
  "reason": "一句话说明"
}}

约束：
- operation 仅当 answerable=true 时填写，其他情况填 null。
- operation.type 必须是列出的值之一；open_analysis 表示笼统的"分析/规律/原因"。
- field / group_by 只能从摘要中"字段:"列出或示例行里出现的字段名中选择，绝不能编造。
- 对"按某字段分布/分组/占比"，请把分类字段名填到 group_by，不要只填 field。
- 拿不准时 answerable=false（宁可多查一次库，也不要基于不完整数据给出错误结论）。
"""
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
        )
        content = (response.choices[0].message.content or "").strip()
        json_match = re.search(r"\{.*\}", content, re.DOTALL)
        if not json_match:
            raise ValueError("answerability_returned_non_json")
        payload = json.loads(json_match.group())
        answerable = str(payload.get("answerable") or "").strip().lower() in {"true", "1", "yes", "是"}
        raw_operation = payload.get("operation")
        operation = raw_operation if isinstance(raw_operation, dict) else None
        if not answerable:
            operation = None
        return {
            "answerable": bool(answerable),
            "operation": operation,
            "reason": str(payload.get("reason") or ""),
            "prompt": prompt,
            "content": content,
            "response": response,
            "fallback": False,
        }
    except Exception as exc:
        return {
            "answerable": False,
            "operation": None,
            "reason": "",
            "prompt": prompt,
            "content": "",
            "response": None,
            "fallback": True,
            "error": str(exc),
        }
