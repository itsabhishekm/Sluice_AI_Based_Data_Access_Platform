"""Chat and agent structured outputs. Source: Structured Outputs Reference, section on the chat bot.

Do not edit the shapes here without changing that reference. Changes against the platform design:
tier_id became role, create_table was removed, scope and view_id were added, and Source/sources were added.
"""
from typing import Literal

from pydantic import BaseModel, Field


class Ids(BaseModel):
    schema_version: str
    user_id: str | None                  # null for visitors
    query_id: str
    role: Literal["visitor", "researcher", "admin"]   # CHANGED: was tier_id
    scope: Literal["catalog", "sample", "view", "admin"]   # ADDED: set by the session
    view_id: str | None                  # ADDED: set when scope is view

class TableRef(BaseModel):
    database: str
    table: str
    schema_name: str

class GuardrailResult(Ids):
    passed: bool
    masked_query: str | None             # only when passed
    failed_section: Literal["pii", "injection", "scope", "content_safety", "disallowed_words"] | None
    code: str | None                     # from guardrail_codes
    description: str | None

class PlannerOutput(Ids):
    action: Literal["visitor_answer", "analyze", "create_view", "retrieve", "analyze_and_retrieve", "clarify"]
    sub_agents: list[str]
    tool_access: list[str]
    user_query: str
    targets: list[TableRef]
    clarify_reason: str | None           # set when action is clarify

class Subquery(BaseModel):
    subquery_id: str
    text: str
    tables: list[TableRef]

class SubAgentOutput(Ids):                  # analyzer and create API
    agent_id: str
    user_query: str
    subqueries: list[Subquery]
    round: int = Field(ge=1)

class SubqueryVerdict(BaseModel):
    subquery_id: str
    approved: bool
    similarity: float = Field(ge=0, le=1)
    groundedness: float = Field(ge=0, le=1)
    correctness: float = Field(ge=0, le=1)
    reason: str | None
    requested_change: str | None

class JudgeVerdict(Ids):
    agent_id: str
    approved: bool                          # true only if every subquery is approved
    verdicts: list[SubqueryVerdict]

class SqlOutput(Ids):
    agent_id: str
    subquery_id: str
    sql: str
    statement_type: Literal["select", "create_view"]   # CHANGED: create_table removed

class FilterResult(Ids):
    agent_id: str
    allowed: bool
    code: str | None
    reason: str | None

class RetrievalResult(Ids):
    chunks: list[dict]                      # text, score, user_id, question_id
    confidence: float = Field(ge=0, le=1)
    answerable: bool                        # false when confidence < 0.5

class GeneratorInput(Ids):
    mode: Literal["answer", "clarify", "blocked", "out_of_scope", "loop_failed", "confirm_sql"]
    code: str | None
    user_query: str | None               # never set when mode is blocked
    results: dict | None
    failed_subquery: Subquery | None
    failure_reason: str | None

class Source(BaseModel):                    # ADDED
    type: Literal["table", "column", "view", "ticket", "flag", "request", "database", "catalog"]
    id: str
    label: str

class GeneratorOutput(Ids):
    message: str
    follow_up_question: str | None
    needs_confirmation: bool
    source_query_ids: list[str]
    sources: list[Source]                   # ADDED: feeds the stream's sources event

class OutputGuardrailResult(Ids):
    passed: bool
    groundedness: float = Field(ge=0, le=1)
    hallucination_flag: bool
    masking_applied: bool
    code: str | None
