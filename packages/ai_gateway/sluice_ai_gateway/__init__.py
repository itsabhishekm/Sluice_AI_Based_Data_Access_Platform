"""The only package that reaches a model. Every model call in the platform goes through LLMGateway."""
from .agent_catalog import AgentCatalog, load_catalog
from .embeddings import Embedder, GatewayEmbedder, HashingEmbedder, embedder_from_env
from .llm import ROUTE_FALLBACKS, LLMGateway, LLMResult, StubBackend, make_gateway
from .tracing import NoopTracer, Tracer, tracer_from_env

__all__ = ["AgentCatalog", "load_catalog", "LLMGateway", "LLMResult", "StubBackend", "NoopTracer", "Tracer", "tracer_from_env",
           "Embedder", "GatewayEmbedder", "HashingEmbedder", "embedder_from_env", "ROUTE_FALLBACKS", "make_gateway"]
