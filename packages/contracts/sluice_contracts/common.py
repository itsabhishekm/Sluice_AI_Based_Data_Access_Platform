"""The one error shape used everywhere (Part 2): {"error": {"code", "message", "detail", "request_id"}}.

request_id is the Langfuse trace id.
"""
from typing import Any

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
