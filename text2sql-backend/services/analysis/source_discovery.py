"""Build safe source candidates from retrieved SQL DDL token streams."""

from __future__ import annotations

from sqlglot import Tokenizer


def _comment_text(tokens: list, index: int) -> str:
    comments = getattr(tokens[index], "comments", None) or []
    return " ".join(str(comment).strip() for comment in comments if str(comment).strip())


def _ddl_sources(ddl: str, dialect: str = "") -> list[tuple[str, str, str]]:
    """Extract CREATE TABLE/VIEW targets from SQL tokens, not text patterns.

    Retrieval documents can contain incomplete field comments.  Tokenization is
    deliberately tolerant of those comments, whereas parsing the whole DDL
    would reject the statement before its CREATE target can be read.
    """
    try:
        tokens = Tokenizer(dialect=dialect or None).tokenize(ddl or "")
    except Exception:
        return []
    discovered = []
    index = 0
    while index < len(tokens):
        if tokens[index].token_type.name != "CREATE":
            index += 1
            continue
        cursor = index + 1
        if cursor < len(tokens) and tokens[cursor].token_type.name == "OR":
            cursor += 2 if cursor + 1 < len(tokens) and tokens[cursor + 1].token_type.name == "REPLACE" else 1
        if cursor >= len(tokens) or tokens[cursor].token_type.name not in {"TABLE", "VIEW"}:
            index += 1
            continue
        source_type = "view" if tokens[cursor].token_type.name == "VIEW" else "table"
        cursor += 1
        if cursor + 2 < len(tokens) and [token.token_type.name for token in tokens[cursor:cursor + 3]] == ["IF", "NOT", "EXISTS"]:
            cursor += 3
        name_parts = []
        while cursor < len(tokens) and tokens[cursor].token_type.name not in {"L_PAREN", "AS"}:
            token = tokens[cursor]
            if token.token_type.name not in {"DOT", "VAR", "IDENTIFIER"} and token.text not in {"`", "\"", "[", "]"}:
                break
            name_parts.append(token.text)
            cursor += 1
        name = "".join(name_parts).strip("`\"[]")
        table_comment = _comment_text(tokens, index)
        # sqlglot can attach a block comment located after the previous
        # statement's semicolon to this CREATE token. A semantic-card block
        # therefore belongs to the preceding table and must never become the
        # next table's display name.
        if table_comment.lstrip().startswith("业务语义卡片"):
            table_comment = ""
        # ClickHouse/MySQL table comments are written after the table's closing
        # parenthesis as ``COMMENT '中文名称'``.  Do not treat a column-level
        # ``COMMENT`` inside that parenthesis as the table description: doing so
        # turns labels such as "企业ID" into the displayed name of a table.
        scan = cursor
        parenthesis_depth = 0
        while scan < len(tokens) and tokens[scan].token_type.name != "SEMICOLON":
            token_type = tokens[scan].token_type.name
            if token_type == "L_PAREN":
                parenthesis_depth += 1
            elif token_type == "R_PAREN" and parenthesis_depth:
                parenthesis_depth -= 1
            elif (
                token_type == "COMMENT"
                and parenthesis_depth == 0
                and scan + 1 < len(tokens)
            ):
                table_comment = tokens[scan + 1].text.strip()
                break
            if not table_comment and token_type == "R_PAREN" and parenthesis_depth == 0:
                table_comment = _comment_text(tokens, scan)
            scan += 1
        if not table_comment and cursor < len(tokens):
            table_comment = _comment_text(tokens, cursor)
        if name:
            discovered.append((name, source_type, table_comment))
        index = max(cursor, index + 1)
    return discovered


def discover_sources_from_ddl(ddl: str, can_view_physical: bool = False, dialect: str = "") -> list[dict]:
    """Return ordered source candidates without parsing comments or columns."""
    sources = []
    seen = set()
    for physical_name, source_type, table_comment in _ddl_sources(ddl, dialect):
        normalized = physical_name.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        # A human-readable DDL comment is safe and more useful than a physical
        # table name. Do not fall back to the physical name merely because the
        # current user has SQL permission.
        display_name = table_comment or f"相关业务数据 {len(sources) + 1}"
        sources.append({
            "source_key": physical_name,
            "internal_physical_name": physical_name,
            "display_name": display_name[:300],
            "physical_name": physical_name if can_view_physical else None,
            "source_type": source_type,
            "reason": "根据当前问题、业务规则和历史查询经验召回，系统将继续自动验证其实际用途。",
            "matched_fields": [],
            "confidence": None,
            "usage": {},
            "status": "candidate",
            "preview_status": "pending",
        })
    return sources
