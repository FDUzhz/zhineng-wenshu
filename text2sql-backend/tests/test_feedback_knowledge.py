import sys
from types import SimpleNamespace

# The lightweight test environment does not install the optional structured
# logging package.  The knowledge extraction helpers do not use logging, so a
# minimal import stub keeps this unit test independent from that extra.
if "structlog" not in sys.modules:
    sys.modules["structlog"] = SimpleNamespace(
        get_logger=lambda **_: SimpleNamespace(),
        stdlib=SimpleNamespace(BoundLogger=object),
    )

from schemas.payloads import AnswerFeedbackRequest
from services.chat_support import (
    build_positive_feedback_memory,
    extract_positive_feedback_knowledge,
)


class _FakeClient:
    def __init__(self, content: str):
        self.content = content
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
        )


def test_positive_feedback_keeps_only_high_confidence_non_sql_knowledge():
    client = _FakeClient('''{
        "items": [
            {"type": "metric", "content": "销售额统计仅汇总已支付且未退款的订单金额。", "confidence": "high"},
            {"type": "rule", "content": "SELECT * FROM orders", "confidence": "high"},
            {"type": "term", "content": "一次性查询结果", "confidence": "medium"}
        ]
    }''')
    request = AnswerFeedbackRequest(
        query="本月销售额是多少",
        answer="销售额为 128 万",
        sql="SELECT SUM(amount) FROM orders",
        feedback_type="like",
        business_logic="按已支付订单汇总销售额，并排除退款订单。",
    )

    items = extract_positive_feedback_knowledge(client, "test-model", request)

    assert items == [{"type": "metric", "content": "销售额统计仅汇总已支付且未退款的订单金额。"}]
    prompt_text = client.calls[0]["messages"][1]["content"]
    assert request.sql not in prompt_text
    assert request.answer not in prompt_text


def test_positive_feedback_document_contains_only_extracted_knowledge():
    document = build_positive_feedback_memory("tenant-a", {
        "type": "rule",
        "content": "退款订单不计入销售额统计。",
    })

    assert "[TENANT:tenant-a]" in document
    assert "退款订单不计入销售额统计。" in document
    assert "问题：" not in document
    assert "结果结论：" not in document
