import pytest
from sqlalchemy.exc import IntegrityError

from core.models import TableSemanticCard


def test_semantic_cards_are_unique_per_tenant_source_and_table(test_db, test_tenant):
    first = TableSemanticCard(
        id="card-1", tenant_id="test_tenant", data_source_id="source-a",
        table_name="orders", card_json={"business_name": "订单"},
    )
    second = TableSemanticCard(
        id="card-2", tenant_id="test_tenant", data_source_id="source-a",
        table_name="orders", card_json={"business_name": "订单明细"},
    )
    test_db.add(first)
    test_db.commit()
    test_db.add(second)

    with pytest.raises(IntegrityError):
        test_db.commit()
