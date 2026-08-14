"""Build bounded, tenant-aware preview SQL from already retrieved DDL."""

from __future__ import annotations

from dataclasses import dataclass
import re

from sqlglot import exp


@dataclass(frozen=True)
class SourcePreviewSpec:
    table_name: str
    selected_columns: list[str]
    sql: str


def build_source_preview_spec_from_columns(
    table_name: str,
    column_names: list[str],
    dialect: str,
    customer_id: str | None,
    *,
    max_columns: int = 8,
    max_rows: int = 20,
) -> SourcePreviewSpec | None:
    """Build a bounded preview from trusted, zero-row schema metadata."""
    isolation_column = next((name for name in column_names if name.lower() == "customerid"), None)
    if isolation_column and not customer_id:
        return None
    visible_columns = [name for name in column_names if name != isolation_column][:max_columns]
    if not visible_columns:
        return None
    table = exp.to_table(table_name, dialect=dialect or None)
    query = exp.select(*[exp.column(name, quoted=True) for name in visible_columns]).from_(table)
    if isolation_column:
        query = query.where(
            exp.column(isolation_column, quoted=True).eq(exp.Literal.string(str(customer_id)))
        )
    return SourcePreviewSpec(
        table_name=table_name,
        selected_columns=visible_columns,
        sql=query.limit(max_rows).sql(dialect=dialect or None),
    )


def build_source_preview_metadata_sql(table_name: str, dialect: str) -> str:
    """Return a zero-row query used only to learn a view's output columns."""
    return exp.select("*").from_(exp.to_table(table_name, dialect=dialect or None)).limit(0).sql(
        dialect=dialect or None
    )


def build_source_preview_describe_sql(table_name: str, dialect: str) -> str | None:
    """Return a database metadata statement for display labels, when supported."""
    if (dialect or "").lower() != "clickhouse":
        return None
    table = exp.to_table(table_name, dialect=dialect)
    return f"DESCRIBE TABLE {table.sql(dialect=dialect)}"


def source_preview_column_labels(describe_rows: list[dict], selected_columns: list[str]) -> dict[str, str]:
    """Map physical fields to unique ClickHouse column comments for display."""
    comments = {
        str(row.get("name")): str(row.get("comment") or "").strip()
        for row in describe_rows or []
        if row.get("name")
    }
    labels = {}
    used = set()
    for column in selected_columns:
        comment = comments.get(column, "")
        label = comment if comment and comment not in used else column
        labels[column] = label
        used.add(label)
    return labels


def label_source_preview_rows(rows: list[dict], labels: dict[str, str]) -> list[dict]:
    """Apply metadata labels only after masking physical fields."""
    return [
        {labels.get(field, field): value for field, value in row.items()}
        for row in rows or []
    ]


SENSITIVE_FIELD_PATTERN = re.compile(
    r"name|姓名|联系人|phone|mobile|tel|电话|手机|email|邮箱|address|地址|身份证|证件|idcard",
    re.IGNORECASE,
)


def mask_source_preview_rows(rows: list[dict], can_view_sensitive: bool = False) -> list[dict]:
    if can_view_sensitive:
        return rows
    masked = []
    for row in rows or []:
        safe_row = {}
        for field, value in row.items():
            if value is None or not SENSITIVE_FIELD_PATTERN.search(str(field)):
                safe_row[field] = value
                continue
            text = str(value)
            if "@" in text:
                prefix, _, domain = text.partition("@")
                safe_row[field] = f"{prefix[:1]}***@{domain}"
            elif len(text) <= 2:
                safe_row[field] = "*" * len(text)
            else:
                safe_row[field] = f"{text[:1]}{'*' * min(6, len(text) - 2)}{text[-1:]}"
        masked.append(safe_row)
    return masked
