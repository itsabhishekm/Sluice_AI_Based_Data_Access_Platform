"""Agents. They never call a model directly: every model call goes through sluice_ai_gateway.LLMGateway."""
from . import general
from .admin import ask_admin
from .analyzer import Analyzer
from .copilot import run_copilot
from .explainers import explain_collusion, explain_drift, judge_shared_purpose
from .intent import extract_intent
from .map_builder import MapDraft, build_map_draft
from .necessity import decide_necessity
from .planner import plan
from .request_text import assess_request_text
from .retrieval import CatalogSearch, KeywordCatalogSearch, QdrantCatalogSearch, RetrievedChunk, index_catalog
from .view_agent import propose_named_view, propose_view, wants_view
from .visitor import VisitorAssistant

__all__ = ["general", "Analyzer", "assess_request_text", "CatalogSearch", "KeywordCatalogSearch", "QdrantCatalogSearch", "index_catalog", "RetrievedChunk", "VisitorAssistant", "ask_admin", "explain_collusion", "explain_drift",
           "extract_intent", "MapDraft", "build_map_draft", "decide_necessity", "judge_shared_purpose", "plan", "propose_named_view", "propose_view", "run_copilot", "wants_view"]
