"""Public API contracts for durable analysis runs."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class CreateAnalysisRunRequest(BaseModel):
    session_id: str
    db_id: str
    question: str
    history_refs: list[str] = Field(default_factory=list)
    llm_id: Optional[str] = None
    reasoning_mode: Literal["auto", "manual"] = "auto"
    template_version_id: Optional[str] = None
    idempotency_key: Optional[str] = None


class InterruptAnalysisRunRequest(BaseModel):
    reason: str = "用户主动中断后续分析"
    rejected_source_ids: list[str] = Field(default_factory=list)


class AnalysisSourcePublic(BaseModel):
    id: str
    display_name: str
    source_type: str
    reason: str = ""
    matched_fields: list = Field(default_factory=list)
    confidence: Optional[float] = None
    usage: dict = Field(default_factory=dict)
    status: str
    preview_artifact_id: Optional[str] = None
    preview_status: str
    physical_name: Optional[str] = None


class AnalysisRunCreatedResponse(BaseModel):
    run_id: str
    status: str
    events_url: str
    snapshot_url: str


class ArtifactFilterCondition(BaseModel):
    field_id: str
    operator: Literal[
        "eq", "neq", "in", "not_in", "between",
        "gt", "gte", "lt", "lte", "contains", "is_null", "is_not_null",
    ]
    value: object = None


class CreateFilteredViewRequest(BaseModel):
    filters: list[ArtifactFilterCondition] = Field(min_length=1, max_length=12)
    mode: Literal["view", "rerun"] = "view"
    recompute_downstream: bool = False
    branch: bool = True
    idempotency_key: Optional[str] = None


class CreateAnalysisTemplateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=2000)
    scope: Literal["personal", "tenant"] = "personal"


class RunAnalysisTemplateRequest(BaseModel):
    session_id: str
    db_id: str
    question: str = Field(min_length=1, max_length=4000)
    parameters: dict = Field(default_factory=dict)
    idempotency_key: Optional[str] = None


class RetryAnalysisStepRequest(BaseModel):
    reason: str = Field(default="用户请求单独重试该步骤", max_length=500)
    idempotency_key: Optional[str] = None


class ResumeAnalysisRunRequest(BaseModel):
    reason: str = Field(default="执行器中断后由用户恢复", max_length=500)
    idempotency_key: Optional[str] = None
