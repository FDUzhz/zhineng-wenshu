"""Structured business-semantic cards used to enrich table DDL retrieval."""

from __future__ import annotations

import json
import re


CARD_LIST_FIELDS = ("aliases", "use_cases", "exclusions", "metrics", "dimensions", "joins")
CARD_TEXT_FIELDS = ("business_name", "description", "grain")
CARD_LABELS = {
    "业务名称": "business_name",
    "业务含义": "description",
    "数据粒度": "grain",
    "业务别名": "aliases",
    "适用问题": "use_cases",
    "不适用问题": "exclusions",
    "可支持指标": "metrics",
    "可用维度": "dimensions",
    "常用关联": "joins",
}
SEMANTIC_CARD_BLOCK = re.compile(
    r"/\*\s*业务语义卡片\s*(?P<body>.*?)\*/",
    flags=re.DOTALL,
)


def normalize_semantic_card(value: dict | None, *, table_name: str = "") -> dict:
    """Return a bounded, JSON-safe semantic card."""
    value = value if isinstance(value, dict) else {}
    card = {"table_name": str(table_name or value.get("table_name") or "").strip()[:300]}
    for field in CARD_TEXT_FIELDS:
        card[field] = str(value.get(field) or "").strip()[:1000]
    for field in CARD_LIST_FIELDS:
        raw = value.get(field) or []
        if isinstance(raw, str):
            raw = re.split(r"[\n,，;；]+", raw)
        seen = set()
        items = []
        for item in raw if isinstance(raw, list) else []:
            text = str(item or "").strip()[:300]
            key = text.lower()
            if text and key not in seen:
                seen.add(key)
                items.append(text)
            if len(items) >= 30:
                break
        card[field] = items
    return card


def semantic_card_to_text(card: dict | None) -> str:
    """Render a card as retrieval-friendly business text."""
    card = normalize_semantic_card(card)
    labels = (
        ("business_name", "业务名称"),
        ("description", "业务含义"),
        ("grain", "数据粒度"),
        ("aliases", "业务别名"),
        ("use_cases", "适用问题"),
        ("exclusions", "不适用问题"),
        ("metrics", "可支持指标"),
        ("dimensions", "可用维度"),
        ("joins", "常用关联"),
    )
    lines = []
    for key, label in labels:
        value = card.get(key)
        if isinstance(value, list):
            value = "、".join(value)
        if value:
            lines.append(f"{label}：{value}")
    return "\n".join(lines)


def enrich_ddl_with_semantic_card(ddl: str, card: dict | None) -> str:
    """Append a parser-safe semantic block to a physical DDL document."""
    text = semantic_card_to_text(card)
    if not text:
        return str(ddl or "").strip()
    safe = text.replace("*/", "* /")
    return f"{str(ddl or '').strip()}\n/* 业务语义卡片\n{safe}\n*/"


def semantic_card_from_ddl(ddl: str, *, table_name: str = "") -> dict:
    """Recover the structured semantic card appended to one DDL document."""
    match = SEMANTIC_CARD_BLOCK.search(str(ddl or ""))
    if not match:
        return normalize_semantic_card(None, table_name=table_name)

    raw: dict[str, object] = {"table_name": table_name}
    for line in match.group("body").splitlines():
        label, separator, value = line.partition("：")
        field = CARD_LABELS.get(label.strip()) if separator else None
        if not field:
            continue
        value = value.strip()
        raw[field] = (
            [item.strip() for item in value.split("、") if item.strip()]
            if field in CARD_LIST_FIELDS
            else value
        )
    return normalize_semantic_card(raw, table_name=table_name)


def strip_semantic_card_from_ddl(ddl: str) -> str:
    """Remove card text when physical DDL needs to be scored independently."""
    return SEMANTIC_CARD_BLOCK.sub("", str(ddl or "")).strip()


def extract_json_object(text: str) -> dict:
    match = re.search(r"\{.*\}", str(text or ""), flags=re.DOTALL)
    if not match:
        raise ValueError("模型未返回 JSON 对象")
    value = json.loads(match.group())
    if not isinstance(value, dict):
        raise ValueError("模型返回格式错误")
    return value


def build_semantic_card_prompt(table_name: str, ddl: str, business_docs: list[str]) -> str:
    docs = "\n".join(f"- {str(item)[:1500]}" for item in (business_docs or [])[:8]) or "暂无直接命中的业务知识"
    return f"""
你是企业数据治理专家。请根据表结构和已有业务知识，为数据表生成一张可供 RAG 检索的业务语义卡片。
不得虚构 DDL 中不存在的字段或关联；不确定的内容应保守表述。

表名：{table_name}
表结构：
{ddl[:14000]}

相关业务知识：
{docs}

只返回 JSON，格式：
{{
  "business_name": "面向业务人员的中文名称",
  "description": "这张表记录什么业务对象和行为",
  "grain": "每行数据代表什么",
  "aliases": ["用户可能使用的业务别名"],
  "use_cases": ["适合回答的典型问题"],
  "exclusions": ["容易混淆但不应使用该表的问题"],
  "metrics": ["可支持的业务指标"],
  "dimensions": ["可分组或筛选的业务维度"],
  "joins": ["仅根据字段和知识可确认的常用关联"]
}}
""".strip()
