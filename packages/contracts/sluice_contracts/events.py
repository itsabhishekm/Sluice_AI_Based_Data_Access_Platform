"""Outbox event topics and payloads (Part 3). Payloads carry ids only, never personal text."""
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class EventTopic(StrEnum):
    REQUEST_SUBMITTED = "request.submitted"
    ACCESS_APPROVED = "access.approved"
    REDECLARE_SUBMITTED = "redeclare.submitted"
    SESSION_CLOSED = "session.closed"
    SESSION_FACTS_READY = "session.facts_ready"
    SESSION_PROCESSED = "session.processed"
    VIEW_REQUESTED = "view.requested"
    VIEW_CREATED = "view.created"
    VIEW_UPDATED = "view.updated"
    VIEW_CHANGED = "view.changed"
    ENFORCEMENT_REQUESTED = "enforcement.requested"


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RequestEvent(_Payload):
    request_id: UUID
    user_id: UUID


class SessionEvent(_Payload):
    session_id: UUID
    user_id: UUID | None = None


class ViewEvent(_Payload):
    view_id: UUID
    version: int
    user_id: UUID


class EnforcementEvent(_Payload):
    enforcement_id: UUID
    user_id: UUID


PAYLOADS: dict[EventTopic, type[_Payload]] = {
    EventTopic.REQUEST_SUBMITTED: RequestEvent,
    EventTopic.ACCESS_APPROVED: RequestEvent,
    EventTopic.REDECLARE_SUBMITTED: RequestEvent,
    EventTopic.SESSION_CLOSED: SessionEvent,
    EventTopic.SESSION_FACTS_READY: SessionEvent,
    EventTopic.SESSION_PROCESSED: SessionEvent,
    EventTopic.VIEW_REQUESTED: ViewEvent,
    EventTopic.VIEW_CREATED: ViewEvent,
    EventTopic.VIEW_UPDATED: ViewEvent,
    EventTopic.VIEW_CHANGED: ViewEvent,
    EventTopic.ENFORCEMENT_REQUESTED: EnforcementEvent,
}


def validate_payload(topic: EventTopic | str, payload: dict) -> dict:
    """Check a payload against its topic and return it as plain JSON-ready data."""
    t = EventTopic(topic)
    return PAYLOADS[t].model_validate(payload).model_dump(mode="json")
