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
    question: str = "",
    preferred_columns: list[str] | None = None,
    max_columns: int = 8,
    max_rows: int = 20,
) -> SourcePreviewSpec | None:
    """Build a bounded, question-oriented preview from schema metadata."""
    isolation_column = next((name for name in column_names if name.lower() == "customerid"), None)
    if isolation_column and not customer_id:
        return None
    visible_columns = select_source_preview_columns(
        column_names,
        question=question,
        preferred_columns=preferred_columns,
        excluded_columns={isolation_column} if isolation_column else set(),
        max_columns=max_columns,
    )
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


_QUESTION_FIELD_HINTS = {
    "数量": ("quantity", "qty", "count", "num", "amount"),
    "总量": ("quantity", "qty", "count", "num", "amount", "total"),
    "金额": ("amount", "money", "price", "total", "fee"),
    "时间": ("time", "date", "created", "updated"),
    "日期": ("time", "date", "created", "updated"),
    "本月": ("time", "date", "created", "updated"),
    "仓库": ("warehouse", "store", "depot"),
    "门店": ("store", "shop"),
    "经销商": ("client", "dealer", "distributor", "customer"),
    "客户": ("client", "customer"),
    "商品": ("product", "goods", "sku", "item"),
    "订单": ("order", "bill", "document"),
    "库存": ("stock", "inventory"),
    "出库": ("out", "exit", "store"),
    "入库": ("in", "instore", "store"),
    "退货": ("return", "refund"),
}


def select_source_preview_columns(
    column_names: list[str],
    *,
    question: str = "",
    preferred_columns: list[str] | None = None,
    excluded_columns: set[str | None] | None = None,
    max_columns: int = 8,
) -> list[str]:
    """Select only fields relevant to the question, with safe deterministic fallback."""
    excluded = {str(column).lower() for column in (excluded_columns or set()) if column}
    by_lower = {str(column).lower(): str(column) for column in column_names if str(column).lower() not in excluded}
    selected = []
    for field in preferred_columns or []:
        actual = by_lower.get(str(field).lower())
        if actual and actual not in selected:
            selected.append(actual)

    question_lower = (question or "").lower()
    hints = [hint for phrase, aliases in _QUESTION_FIELD_HINTS.items() if phrase in question_lower for hint in aliases]
    scored = []
    for index, field in enumerate(by_lower.values()):
        lowered = field.lower()
        score = sum(1 for hint in hints if hint in lowered)
        if score:
            scored.append((-score, index, field))
    for _, _, field in sorted(scored):
        if field not in selected:
            selected.append(field)

    # If schema names and the question have no usable overlap, preserve the
    # former bounded preview rather than returning an unusable empty table.
    if not selected:
        selected = list(by_lower.values())
    return selected[:max_columns]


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
