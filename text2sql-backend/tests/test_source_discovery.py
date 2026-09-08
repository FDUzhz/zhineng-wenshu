from services.analysis.source_discovery import discover_sources_from_ddl


def test_source_discovery_hides_physical_names_without_permission():
    ddl = "CREATE TABLE sales_orders (id INT); CREATE VIEW customer_summary AS SELECT 1;"

    sources = discover_sources_from_ddl(ddl, can_view_physical=False)

    assert len(sources) == 2
    assert sources[0]["display_name"] == "相关业务数据 1"
    assert sources[0]["physical_name"] is None
    assert sources[1]["source_type"] == "view"


def test_source_discovery_shows_names_with_permission_and_deduplicates():
    ddl = "CREATE TABLE `orders` (id INT); CREATE TABLE orders (id INT);"

    sources = discover_sources_from_ddl(ddl, can_view_physical=True)

    assert len(sources) == 1
    assert sources[0]["display_name"] == "相关业务数据 1"
    assert sources[0]["physical_name"] == "orders"


def test_source_discovery_prefers_table_comment_as_business_name():
    ddl = "-- 会员档案\nCREATE TABLE `mka_memberses` (Id Int32) COMMENT '会员主数据表';"

    sources = discover_sources_from_ddl(ddl, can_view_physical=True, dialect="clickhouse")

    assert sources[0]["display_name"] == "会员主数据表"
    assert sources[0]["physical_name"] == "mka_memberses"


def test_source_discovery_never_uses_column_comment_as_table_name():
    ddl = """
        CREATE TABLE `lgs_clientstock` (
          CustomerId Nullable(Int32) COMMENT '企业ID',
          MonthEndStock Int32 COMMENT '期末库存'
        ) ENGINE = MergeTree;
    """

    sources = discover_sources_from_ddl(ddl, can_view_physical=True, dialect="clickhouse")

    assert sources[0]["source_key"] == "lgs_clientstock"
    assert sources[0]["display_name"] == "相关业务数据 1"
    assert sources[0]["physical_name"] == "lgs_clientstock"


def test_source_discovery_tokenizes_incomplete_clickhouse_comment_ddl():
    ddl = """
        CREATE TABLE `mka_memberses` (
          Id Int32 -- 会员ID,
          CustomerId Nullable(Int32) -- 客户ID
        ) ENGINE = MergeTree ORDER BY Id;
    """

    sources = discover_sources_from_ddl(ddl, can_view_physical=True, dialect="clickhouse")

    assert [(source["source_key"], source["source_type"]) for source in sources] == [("mka_memberses", "table")]


def test_semantic_card_after_previous_table_does_not_become_next_table_name():
    ddl = """CREATE TABLE fls_firstbuy_member (MemberId INT)
/* 首购会员表 */;
/* 业务语义卡片
业务名称：首购会员明细表
适用问题：首购会员数
*/

CREATE TABLE mka_member_different_store_record (MemberId INT)
/* 会员跨店记录表 */;"""

    sources = discover_sources_from_ddl(ddl, can_view_physical=True, dialect="clickhouse")

    assert sources[0]["display_name"] == "首购会员表"
    assert sources[1]["display_name"] == "会员跨店记录表"
