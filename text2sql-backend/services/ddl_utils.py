"""Utilities for producing and consuming parser-safe schema DDL.

DDL stored in the vector index is both model context and security metadata. It
must therefore remain syntactically valid and must never invent columns when
the datasource did not return any.
"""

from __future__ import annotations

from collections.abc import Iterable

import sqlglot
from sqlglot import exp


def quote_identifier(value: str) -> str:
    """Quote one identifier component using SQL backtick escaping."""
    return f"`{str(value).replace('`', '``')}`"


def _safe_block_comment(value: object) -> str:
    """Return single-line text that cannot terminate a block comment."""
    return " ".join(str(value or "").replace("*/", "* /").split())


def render_create_table_ddl(
    *,
    table_name: str,
    columns: Iterable[tuple[str, str, str]],
    database: str = "",
    table_comment: str = "",
) -> str:
    """Render a minimal CREATE TABLE accepted by SQL parsers.

    Comments deliberately use ``/* ... */``. A line comment placed before a
    comma makes that comma part of the comment, corrupting the column list.
    Empty metadata stays empty instead of becoming a fictitious column.
    """
    qualified_name = quote_identifier(table_name)
    if database:
        qualified_name = f"{quote_identifier(database)}.{qualified_name}"

    definitions: list[str] = []
    for name, data_type, comment in columns:
        safe_comment = _safe_block_comment(comment)
        suffix = f" /* {safe_comment} */" if safe_comment else ""
        safe_type = str(data_type or "String").strip() or "String"
        definitions.append(f"  {quote_identifier(name)} {safe_type}{suffix}")

    if definitions:
        ddl = f"CREATE TABLE {qualified_name} (\n" + ",\n".join(definitions) + "\n)"
    else:
        # SQLGlot accepts an empty schema. Callers can then see that no columns
        # were confirmed and keep tenant isolation fail-closed.
        ddl = f"CREATE TABLE {qualified_name} ()"

    safe_table_comment = _safe_block_comment(table_comment)
    if safe_table_comment:
        ddl += f"\n/* table comment: {safe_table_comment} */"
    return ddl + ";"


def ddl_has_columns(ddl: str, dialect: str = "") -> bool:
    """Return whether parser-confirmed CREATE TABLE columns are present."""
    try:
        statements = sqlglot.parse(ddl or "", read=dialect or None)
    except Exception:
        return False
    return any(
        isinstance(statement, exp.Create)
        and any(isinstance(node, exp.ColumnDef) for node in statement.find_all(exp.ColumnDef))
        for statement in statements
    )


def _inline_comment_offset(line: str) -> int:
    """Find a SQL line-comment marker that is outside quoted text."""
    quote = ""
    index = 0
    while index < len(line) - 1:
        char = line[index]
        if quote:
            if char == quote:
                # SQL escapes quote characters by doubling them.
                if index + 1 < len(line) and line[index + 1] == quote:
                    index += 2
                    continue
                quote = ""
            elif char == "\\" and quote in {"'", '"'}:
                index += 2
                continue
        elif char in {"'", '"', "`"}:
            quote = char
        elif (
            char == "-"
            and line[index + 1] == "-"
            and (index == 0 or line[index - 1].isspace())
        ):
            return index
        index += 1
    return -1


def normalize_legacy_ddl_comments(ddl: str) -> str:
    """Repair DDL emitted by the former ``column -- comment,`` serializer.

    This repair is intentionally narrow: standalone comments are untouched,
    while inline comments become block comments and their swallowed trailing
    column separator is restored before the comment.
    """
    if not ddl or "--" not in ddl:
        return ddl or ""

    lines = str(ddl).splitlines()
    repaired: list[str] = []
    for index, line in enumerate(lines):
        comment_offset = _inline_comment_offset(line)
        if comment_offset < 0:
            repaired.append(line)
            continue

        prefix = line[:comment_offset]
        definition = prefix.strip()
        # Preserve standalone comments exactly. They cannot swallow a column
        # separator and may carry useful human-authored DDL documentation.
        if not definition or definition.endswith(";"):
            repaired.append(line)
            continue
        indent = prefix[:len(prefix) - len(prefix.lstrip())]
        comment = line[comment_offset + 2:].strip().rstrip()
        next_significant = next(
            (candidate.lstrip() for candidate in lines[index + 1:] if candidate.strip()),
            "",
        )
        # A comma on the final column can be legitimate comment text. The old
        # serializer only inserted a separator when another definition follows.
        has_separator = comment.endswith(",") and not next_significant.startswith(")")
        if has_separator:
            comment = comment[:-1].rstrip()
        safe_comment = _safe_block_comment(comment)
        separator = "," if has_separator and not definition.endswith(",") else ""
        suffix = f" /* {safe_comment} */" if safe_comment else ""
        repaired.append(f"{indent}{definition}{separator}{suffix}")
    return "\n".join(repaired)
