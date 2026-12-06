"""Access-request model outputs: pe-1, cr-1, rr-1 and the decision record dr-1.

Source: Structured Outputs Reference, "Access request". Shapes follow the examples there.
"""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class DatasetNeed(BaseModel):
    table_id: UUID
    supporting_sentence: str


class Intent(BaseModel):
    planned_activity: str
    methods: list[str]
    expected_output: Literal["publication", "thesis", "internal_analysis", "model_training", "benchmark", "other"]
    datasets_needed: list[DatasetNeed]


class Knowledge(BaseModel):
    topics: list[str]
    methods: list[str]
    data_types: list[str]
    recency_years: int = Field(ge=0)
    authorship: Literal["first", "co_author", "supervisor_work", "none"]
    indirect: bool


class ProfileExtraction(BaseModel):
    """pe-1: one dimension of the applicant's profile."""
    schema_version: Literal["pe-1"] = "pe-1"
    request_id: UUID
    dimension: Literal["interest", "intent", "knowledge"]
    summary: str = Field(max_length=300)
    topic_ids: list[UUID] = Field(default_factory=list)
    unmatched_phrases: list[str] = Field(default_factory=list)
    intent: Intent | None = None
    knowledge: Knowledge | None = None


CheckKey = Literal[
    "interest_to_intent", "intent_to_data", "knowledge_to_interest", "knowledge_to_intent",
    "domain_consistency", "authorship_links", "identity_affiliation", "text_specificity", "duplication", "text_consistency",
]


class Evidence(BaseModel):
    kind: Literal["quote", "link", "email_domain", "similarity"]
    text: str
    ref: str | None = None


class CheckResult(BaseModel):
    """cr-1: the result of one check. Nine keys here, while the prototype shows twelve (open point in Part 1)."""
    schema_version: Literal["cr-1"] = "cr-1"
    request_id: UUID
    check_key: CheckKey
    component: Literal["consistency", "verification", "exposure", "specificity"]
    status: Literal["scored", "not_checked"]
    score: float | None = Field(default=None, ge=0, le=1)
    evidence: list[Evidence] = Field(default_factory=list)
    not_checked_reason: str | None = None
    method: Literal["embedding", "rubric", "lookup", "rule"]


class TextDimension(BaseModel):
    """One judged aspect of the applicant's written answers. Higher is better: 1 means clear, specific or consistent."""
    score: float = Field(ge=0, le=1)
    reason: str                      # one plain sentence an admin can read
    quote: str | None = None         # a short passage copied word for word from the applicant's text, or None


class TextAssessment(BaseModel):
    """What the profiler's text agent returns about a request form (Part 1: interest to intent, text specificity, text consistency)."""
    interest_to_intent: TextDimension
    text_consistency: TextDimension
    text_specificity: TextDimension


class Components(BaseModel):
    consistency: float = Field(ge=0, le=1)
    verification: float = Field(ge=0, le=1)
    exposure: float = Field(ge=0, le=1)
    specificity: float = Field(ge=0, le=1)


class Finding(BaseModel):
    text: str
    check_keys: list[str]


class MissingItem(BaseModel):
    text: str
    would_lower_score_by: float


class RiskReport(BaseModel):
    """rr-1: the report the admin reads. Never shown to the researcher."""
    schema_version: Literal["rr-1"] = "rr-1"
    request_id: UUID
    rubric_version: str
    weight_set_id: UUID
    components: Components
    risk_index: float = Field(ge=0, le=100)
    band: Literal["low", "medium", "high"]
    confidence: Literal["low", "medium", "high"]
    floor_applied: Literal["verification"] | None = None
    top_findings: list[Finding]
    missing_items: list[MissingItem] = Field(default_factory=list)
    suggested_action: Literal["approve_standard", "approve_staged", "hold_or_reduce", "decline_with_reason"]


class DecisionRecord(BaseModel):
    """dr-1: what the admin decided, written in the same transaction as grants and audit."""
    schema_version: Literal["dr-1"] = "dr-1"
    subject_type: Literal["access_request"] = "access_request"
    subject_id: UUID
    outcome: Literal["approved", "declined", "more_info_needed"]
    table_ids: list[UUID] = Field(default_factory=list)
    expires_at: str | None = None
    reason: str
    admin_id: UUID
    report_snapshot_id: UUID
