"""Pydantic twins of the strict JSON schemas used by the intent extractor and the explainers."""
from typing import Literal

from pydantic import BaseModel, Field


class SessionIntent(BaseModel):
    summary: str = Field(max_length=300)
    topics: list[str] = Field(max_length=6)
    activity_type: Literal["explore", "aggregate", "row_level", "export", "join", "other"]
    specificity: Literal["broad", "targeted", "individual"]
    confidence: Literal["low", "medium", "high"]


class Explanation(BaseModel):
    """drift_explanation (up to 120 words) and collusion_explanation (up to 150 words): a summary that cites evidence ids."""
    summary: str
    cited_evidence_ids: list[str]


class SharedPurpose(BaseModel):
    plausibility: Literal["plausible_joint_work", "partly_plausible", "not_plausible"]
    reason: str
    overlapping_topics: list[str]
    missing_declaration: bool


class Necessity(BaseModel):
    verdict: Literal["necessary", "partly", "not_necessary"]
    reason: str
    cells_needed: list[str]
    cells_not_needed: list[str]


class CopilotStep(BaseModel):
    """One move of the admin copilot: call one read-only tool, or give the final answer with the evidence ids it rests on."""
    action: Literal["tool", "answer"]
    tool: str | None = None
    args: dict = Field(default_factory=dict)
    answer: str | None = None
    cited_evidence_ids: list[str] = Field(default_factory=list)
