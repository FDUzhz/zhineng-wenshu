import logging

import sqlglot
from sqlglot import exp

from services.analysis.source_selection import enrich_source_candidates
from services.ddl_utils import ddl_has_columns, normalize_legacy_ddl_comments, render_create_table_ddl


LEGACY_CLICKHOUSE_DDL = """CREATE TABLE `mka_memberses` (
  Id Int32 -- 会员ID,
  CustomerId Nullable(Int32) -- 客户ID,
  IsDeleted Nullable(Int8) -- 是否删除
);"""


def test_rendered_ddl_is_parseable_and_escapes_metadata():
    ddl = render_create_table_ddl(
        database="analytics",
        table_name="order`items",
        columns=[
            ("select", "Nullable(String)", "line one\ncloses */ comment"),
            ("CustomerId", "Int32", "租户"),
        ],
        table_comment="订单 */ 明细",
    )

    parsed = sqlglot.parse_one(ddl, read="clickhouse")

    assert isinstance(parsed, exp.Create)
    assert "`analytics`.`order``items`" in ddl
    assert "`select` Nullable(String)" in ddl
    assert "*/ comment" not in ddl


def test_empty_metadata_does_not_invent_a_column():
    ddl = render_create_table_ddl(table_name="unavailable", columns=[])

    assert "unknown_column" not in ddl
    assert ddl_has_columns(ddl, "clickhouse") is False


def test_legacy_inline_comments_are_repaired_before_ast_parsing(caplog):
    repaired = normalize_legacy_ddl_comments(LEGACY_CLICKHOUSE_DDL)

    with caplog.at_level(logging.WARNING, logger="sqlglot"):
        parsed = sqlglot.parse(
            normalize_legacy_ddl_comments(LEGACY_CLICKHOUSE_DDL),
            read="clickhouse",
        )
        enriched = enrich_source_candidates(
            LEGACY_CLICKHOUSE_DDL,
            [{"source_key": "mka_memberses"}],
            "clickhouse",
        )

    assert "Id Int32, /* 会员ID */" in repaired
    assert "IsDeleted Nullable(Int8) /* 是否删除 */" in repaired
    assert len(parsed) == 1
    assert [column.name for column in parsed[0].find_all(exp.ColumnDef)] == [
        "Id", "CustomerId", "IsDeleted",
    ]
    assert enriched[0]["selection_columns"] == ["Id", "CustomerId", "IsDeleted"]
    assert "unsupported syntax" not in caplog.text


def test_legacy_repair_does_not_touch_comment_markers_inside_literals():
    ddl = "CREATE TABLE flags (value String DEFAULT 'keep -- this');"

    assert normalize_legacy_ddl_comments(ddl) == ddl
