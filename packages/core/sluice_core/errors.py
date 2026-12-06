"""The Part 2 error catalog. Every API failure is a SluiceError, rendered in one shape by the API layer."""
from typing import Any

# code -> HTTP status
CATALOG: dict[str, int] = {
    "bad_request": 400, "unauthenticated": 401,
    "forbidden": 403, "no_grant": 403, "audit_required": 403, "same_admin": 403, "enforced": 403,
    "not_found": 404,
    "request_open": 409, "email_taken": 409, "appeal_exists": 409, "idempotency_conflict": 409,
    "stale_etag": 412,
    "step_incomplete": 422, "column_not_allowed": 422, "decision_required": 422, "widening_needs_note": 422,
    "rate_limited": 429,
    "blocked_by_guardrail": 451,
    "upstream_unavailable": 503,
}


class SluiceError(Exception):
    def __init__(self, code: str, message: str = "", detail: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None):
        if code not in CATALOG:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(message or code)
        self.code, self.message = code, message or code.replace("_", " ")
        self.detail, self.headers = detail or {}, headers or {}

    @property
    def status(self) -> int:
        return CATALOG[self.code]


def rate_limited(retry_after: int) -> SluiceError:
    return SluiceError("rate_limited", detail={"retry_after": retry_after}, headers={"Retry-After": str(retry_after)})
