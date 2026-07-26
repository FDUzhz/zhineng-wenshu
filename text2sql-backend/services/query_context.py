"""Query context and trace models used by the question-answering workflow."""

import time
from dataclasses import asdict, dataclass, field


@dataclass
class QueryContext:
    """User, tenant, data source and model context for one query."""

    tenant_id: str
    username: str
    role: str
    active_db_name: str
    active_db_type: str
    selected_llm_id: str
    llm_model: str
    isolation_customer_id: str | None = None
    original_query: str = ""
    rewritten_query: str = ""
    force_refresh: bool = False

    def to_trace(self) -> dict:
        payload = asdict(self)
        payload.pop("isolation_customer_id", None)
        return payload


@dataclass
class RetrievedContext:
    """Structured RAG context shared by prompt building, trace and later tools."""

    ddl: str = ""
    rule_docs: list[str] = field(default_factory=list)
    rule_prompt: str = ""
    similar_items: list = field(default_factory=list)
    similar_sql_hint: str = ""
    forced_table_candidates: set[str] = field(default_factory=set)
    forbidden_table_candidates: set[str] = field(default_factory=set)
    confidence: float = 0.0
    retrieval_quality: dict[str, float] = field(default_factory=dict)
    missing_slots: list[str] = field(default_factory=list)

    def to_trace(self) -> dict:
        return {
            "ddl_chars": len(self.ddl or ""),
            "rule_count": len(self.rule_docs or []),
            "similar_sql_count": len(self.similar_items or []),
            "forced_tables": sorted(self.forced_table_candidates or []),
            "forbidden_tables": sorted(self.forbidden_table_candidates or []),
            "confidence": self.confidence,
            "quality": self.retrieval_quality,
            "missing_slots": self.missing_slots,
        }


@dataclass
class QueryTrace:
    """Small event trace inspired by agent workflows."""

    events: list[dict] = field(default_factory=list)

    def add(self, stage: str, detail: dict | None = None):
        self.events.append({
            "stage": stage,
            "ts": round(time.time(), 3),
            "detail": detail or {},
        })
