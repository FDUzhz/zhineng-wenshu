"""Lightweight conversation-context gate for follow-up questions."""

import json
import re


def compact_history_for_context_gate(history: list, max_turns: int = 4, include_sql: bool = True) -> str:
    """Build bounded, business-facing context for query rewriting.

    Keep the original user wording, the previously resolved standalone
    question and a business summary of executed SQL.  Raw SQL is deliberately
    excluded: it adds tokens and can bias a follow-up toward implementation
    details instead of the user's intended business question.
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
