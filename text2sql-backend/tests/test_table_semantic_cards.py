from services.table_semantic_cards import (
    enrich_ddl_with_semantic_card,
    normalize_semantic_card,
    semantic_card_from_ddl,
    semantic_card_to_text,
)
from services.rag_retriever import extract_table_names_from_ddl


def test_semantic_card_is_bounded_and_enriches_parseable_ddl():
    card = normalize_semantic_card({
        "business_name": "防伪码查询记录",
        "aliases": ["防伪查询", "防伪查询", "验真"],
        "metrics": "查询次数\n异常查询数",
    }, table_name="lgs_fakeqrecs")
    ddl = enrich_ddl_with_semantic_card(
        "CREATE TABLE lgs_fakeqrecs (Id String, FQryStatus Int8);", card
    )

    assert card["aliases"] == ["防伪查询", "验真"]
    assert "可支持指标：查询次数、异常查询数" in semantic_card_to_text(card)
    assert extract_table_names_from_ddl(ddl) == {"lgs_fakeqrecs"}
    recovered = semantic_card_from_ddl(ddl, table_name="lgs_fakeqrecs")
    assert recovered["business_name"] == "防伪码查询记录"
    assert recovered["aliases"] == ["防伪查询", "验真"]
