"""The external action store that really throttles or suspends an account. ASSUMPTION: the vendor is an open decision
(Part 8), so the worker depends on this protocol, and the demo uses FakeActionStore."""
from typing import Protocol


class ActionStore(Protocol):
    def apply(self, enforcement_id: str, user_id: str, action: str) -> str:
        """Perform the action and return the store's reference id. Calling twice with the same enforcement_id must return the same ref."""


class FakeActionStore:
    def __init__(self):
        self.applied: dict[str, tuple[str, str, str]] = {}

    def apply(self, enforcement_id, user_id, action):
        ref = f"fake-{enforcement_id}"
        self.applied[ref] = (enforcement_id, user_id, action)
        return ref
