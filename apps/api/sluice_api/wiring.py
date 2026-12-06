"""Production wiring from environment variables. Tests build Deps by hand instead."""
import os
from pathlib import Path

from sluice_agents import CatalogSearch, KeywordCatalogSearch, QdrantCatalogSearch, VisitorAssistant, index_catalog
from sluice_ai_gateway import ROUTE_FALLBACKS, LLMGateway, embedder_from_env, load_catalog, tracer_from_env
from sluice_ai_gateway.llm import LiteLLMBackend
from sluice_core.limits import limiter_from_url
from sluice_core.logs import get_logger
from sluice_core.logs import setup as setup_logging
from sluice_database import catalog as catalog_repo
from sluice_database import near_copy
from sluice_database.engine import make_engine

from .deps import Deps
from .main import create_app

ROOT = Path(__file__).resolve().parents[3]


def build_app():
    setup_logging("api")
    log = get_logger("api")
    near_copy.configure_from_env(dict(os.environ))
    control = make_engine(os.environ["SLUICE_DATABASE_URL"])
    data_url = os.environ.get("SLUICE_DATA_DATABASE_URL")
    catalog = load_catalog(os.environ.get("SLUICE_AGENT_CATALOG", ROOT / "infra" / "litellm" / "agent_catalog.yaml"))
    tracer = tracer_from_env()
    gateway = LLMGateway(LiteLLMBackend(os.environ["SLUICE_LLM_GATEWAY_URL"], os.environ["SLUICE_LLM_GATEWAY_KEY"]),
                         fallbacks=ROUTE_FALLBACKS, tracer=tracer)
    def load_entries():       # catalog-only entries: no data value can reach the visitor search
        with control.connect() as c:
            return catalog_repo.visitor_entries(c)
    vector = None
    if os.environ.get("SLUICE_QDRANT_URL"):   # meaning-based search, with the keyword search as the fallback
        vector = QdrantCatalogSearch(os.environ["SLUICE_QDRANT_URL"], os.environ.get("SLUICE_QDRANT_COLLECTION", "catalog"),
                                     embedder_from_env(dict(os.environ)), KeywordCatalogSearch([]), api_key=os.environ.get("SLUICE_QDRANT_API_KEY"))
        try:   # fill the index now, so a fresh Qdrant is not silently empty (safe to repeat: point ids are stable)
            n = index_catalog(vector.url, vector.collection, vector.embedder, load_entries(), api_key=os.environ.get("SLUICE_QDRANT_API_KEY"))
            log.step("catalog indexed into Qdrant", entries=n)
        except Exception as e:  # noqa: BLE001 - search still works through the keyword path
            log.warn("could not index the catalog into Qdrant; using keyword search only", reason=str(e)[:120])
    search = CatalogSearch(load_entries, vector)
    deps = Deps(control=control, data=make_engine(data_url) if data_url else None, gateway=gateway, catalog=catalog,
                visitor=VisitorAssistant(gateway, catalog, search), secret=os.environ["SLUICE_AUTH_SECRET"],
                tracer=tracer, limits=limiter_from_url(os.environ.get("SLUICE_REDIS_URL")),
                token_ttl=int(os.environ.get("SLUICE_TOKEN_TTL_SECONDS", "3600")),
                identity_key=os.environ["SLUICE_IDENTITY_HASH_KEY"].encode() if os.environ.get("SLUICE_IDENTITY_HASH_KEY") else None,
                term_key=os.environ["SLUICE_TERM_HASH_KEY"].encode() if os.environ.get("SLUICE_TERM_HASH_KEY") else None,
                embedder=embedder_from_env(dict(os.environ)))
    log.step("api wired", data_plane=bool(deps.data), qdrant=bool(os.environ.get("SLUICE_QDRANT_URL")), redis=bool(os.environ.get("SLUICE_REDIS_URL")),
             collusion_capture=bool(deps.identity_key or deps.term_key))
    return create_app(deps)
