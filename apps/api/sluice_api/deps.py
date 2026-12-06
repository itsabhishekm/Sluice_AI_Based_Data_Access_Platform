"""What the routes need, gathered in one object so tests can swap any part."""
from dataclasses import dataclass, field
from typing import Any

from sluice_agents import VisitorAssistant
from sluice_ai_gateway import AgentCatalog, LLMGateway, NoopTracer, Tracer
from sluice_core.limits import Limiter, MemoryLimiter


@dataclass
class Deps:
    control: Any
    data: Any | None
    gateway: LLMGateway
    catalog: AgentCatalog
    visitor: VisitorAssistant
    secret: str
    token_ttl: int = 3600
    tracer: Tracer = field(default_factory=NoopTracer)
    limits: Limiter = field(default_factory=MemoryLimiter)          # Redis when SLUICE_REDIS_URL is set
    idempotency: dict[str, tuple[int, Any]] = field(default_factory=dict)
    # Collusion capture (design section 6). Keys are held outside the database; with no keys nothing is captured.
    identity_key: bytes | None = None
    term_key: bytes | None = None
    embedder: Any | None = None
