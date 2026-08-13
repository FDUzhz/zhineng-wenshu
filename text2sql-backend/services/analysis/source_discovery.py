"""Build safe, user-facing source descriptions from retrieved DDL."""

from __future__ import annotations

import re


CREATE_TABLE_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|VIEW)\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r"(?P<name>[`\"\[]?[\w.\-]+[`\"\]]?)",
    re.IGNORECASE,
)
TABLE_COMMENT_RE = re.compile(r"COMMENT\s*(?:=|ON\s+TABLE\s+[^\s]+\s+IS)?\s*['\"](?P<comment>[^'\"]+)", re.IGNORECASE)


def discover_sources_from_ddl(ddl: str, can_view_physical: bool = False) -> list[dict]:
    """Return ordered source candidates without exposing DDL or columns."""
    matches = list(CREATE_TABLE_RE.finditer(ddl or ""))
    sources = []
    seen = set()
    for index, match in enumerate(matches, start=1):
        physical_name = match.group("name").strip("`\"[]")
        normalized = physical_name.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        block_end = matches[index].start() if index < len(matches) else len(ddl or "")
        block = (ddl or "")[match.start():block_end]
        comment_match = TABLE_COMMENT_RE.search(block)
        business_name = comment_match.group("comment").strip() if comment_match else ""
        display_name = business_name or (physical_name if can_view_physical else f"相关业务数据 {len(sources) + 1}")
        sources.append({
            "source_key": physical_name,
            "internal_physical_name": physical_name,
            "display_name": display_name[:300],
            "physical_name": physical_name if can_view_physical else None,
            "source_type": "view" if re.match(r"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW", block, re.I) else "table",
            "reason": "根据当前问题、业务规则和历史查询经验召回，系统将继续自动验证其实际用途。",
            "matched_fields": [],
            "confidence": None,
            "usage": {},
            "status": "candidate",
            "preview_status": "pending",
        })
    return sources
