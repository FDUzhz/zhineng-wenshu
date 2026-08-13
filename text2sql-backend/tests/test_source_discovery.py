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
    assert sources[0]["display_name"] == "orders"
    assert sources[0]["physical_name"] == "orders"
