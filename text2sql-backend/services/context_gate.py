"""Lightweight conversation-context gate for follow-up questions."""

import json
import re


DEPENDENCY_MARKERS = [
    "这个", "那个", "它", "他们", "这些", "上述", "上面", "刚才", "前面",
    "继续", "再看", "换成", "改成", "只看", "那如果", "如果是", "呢",
    "按这个", "基于上面", "对这些",
]


def compact_history_for_context_gate(history: list, max_turns: int = 2, include_sql: bool = True) -> str:
    """Build a tiny history string for context-dependency classification or rewrite."""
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
            content = str(m.get("content", "")).strip()
            sql = str(m.get("sql", "")).strip()
            if content:
                current_turn.append(f"AI: {content[:160]}")
            elif include_sql and sql:
                current_turn.append(f"AI SQL: {sql[:160]}")
    if current_turn:
        turn_items.append(current_turn)

    items = []
    for turn in turn_items[-max_turns:]:
        items.extend(turn)
    return "\n".join(items)


def has_obvious_context_dependency(query: str) -> bool:
    """Fast hard rule for explicit follow-up wording."""
    q = (query or "").strip()
    if not q:
        return False
    return any(marker in q for marker in DEPENDENCY_MARKERS)


def classify_context_need_with_llm(client, model: str, query: str, history: list) -> tuple[bool, str, str]:
    """
    Use a small/fast LLM call to decide whether the latest query needs history.

    Returns: (use_context, reason, source)
    """
    history_text = compact_history_for_context_gate(history, max_turns=2)
    if not history_text:
        return False, "no_history", "rule"

    prompt = f"""
你是对话上下文依赖判断器。判断【最新问题】是否必须依赖历史对话才能完整理解。
只输出 JSON，不要输出解释性文字：
{{"use_context": true/false, "reason": "简短原因"}}

判断标准：
- 如果最新问题省略了业务主体、指标、筛选对象，且需要历史补全，则 use_context=true。
- 如果最新问题本身已经是完整独立的数据查询问题，则 use_context=false。
- 不要判断能否生成 SQL，只判断是否需要历史上下文。

历史对话：
{history_text}

最新问题：
{query}
"""
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
        )
        content = (resp.choices[0].message.content or "").strip()
        json_match = re.search(r"\{.*\}", content, re.DOTALL)
        if not json_match:
            return False, "classifier_returned_non_json", "llm_fallback"
        payload = json.loads(json_match.group())
        return bool(payload.get("use_context")), str(payload.get("reason") or ""), "llm"
    except Exception as e:
        return False, f"classifier_failed: {str(e)}", "llm_fallback"


def should_use_conversation_context(client, model: str, query: str, history: list) -> tuple[bool, str, str]:
    """Decide whether to load history and run query rewrite."""
    if not history:
        return False, "no_history", "rule"
    if has_obvious_context_dependency(query):
        return True, "obvious_follow_up_marker", "rule"
    return classify_context_need_with_llm(client, model, query, history)
