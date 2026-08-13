"""Build bounded, tenant-aware preview SQL from already retrieved DDL."""

from __future__ import annotations

from dataclasses import dataclass
import re

import sqlglot
from sqlglot import exp


@dataclass(frozen=True)
class SourcePreviewSpec:
    table_name: str
    selected_columns: list[str]
    sql: str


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


def build_source_preview_spec(
    ddl: str,
    table_name: str,
    dialect: str,
    customer_id: str | None,
    *,
    max_columns: int = 8,
    max_rows: int = 20,
) -> SourcePreviewSpec | None:
    """Build a bounded SELECT for a table or view present in retrieved DDL.

    ``CREATE VIEW ... AS SELECT ...`` does not contain ``ColumnDef`` nodes, so
    view output names must be read from the optional view column list or from
    the top-level SELECT projections.  Keeping an explicit projection lets the
    caller mask sensitive values and avoids turning source preview into an
    unbounded ``SELECT *``.
    """
    target = table_name.lower().split(".")[-1]
    for statement in sqlglot.parse(ddl or "", read=dialect or None, error_level="ignore"):
        if not isinstance(statement, exp.Create):
            continue
        schema = statement.this
        table = schema.this if isinstance(schema, exp.Schema) else schema
        parsed_name = getattr(table, "name", "")
        if not parsed_name or parsed_name.lower() != target:
            continue
        column_names = [column.name for column in statement.find_all(exp.ColumnDef) if column.name]
        if not column_names and str(statement.args.get("kind") or "").upper() == "VIEW":
            if isinstance(schema, exp.Schema):
                column_names = [
                    str(identifier.name)
                    for identifier in schema.expressions
                    if getattr(identifier, "name", "")
                ]
            if not column_names:
                view_query = statement.args.get("expression")
                if isinstance(view_query, exp.Select):
                    # A star has no stable output schema in the retrieved DDL.
                    # Refuse it instead of guessing columns or bypassing tenant
                    # isolation; explicit view projections remain previewable.
                    column_names = [
                        str(projection.output_name)
                        for projection in view_query.expressions
                        if projection.output_name
                        and projection.output_name != "*"
                        and not isinstance(projection, exp.Star)
                    ]
        isolation_column = next((name for name in column_names if name.lower() == "customerid"), None)
        visible_columns = [name for name in column_names if name != isolation_column][:max_columns]
        if not visible_columns:
            return None

        query = exp.select(*[exp.column(name, quoted=True) for name in visible_columns]).from_(table.copy())
        if isolation_column and customer_id:
            query = query.where(
                exp.column(isolation_column, quoted=True).eq(exp.Literal.string(str(customer_id)))
            )
        query = query.limit(max_rows)
        return SourcePreviewSpec(
            table_name=table_name,
            selected_columns=visible_columns,
            sql=query.sql(dialect=dialect or None),
        )
    return None
