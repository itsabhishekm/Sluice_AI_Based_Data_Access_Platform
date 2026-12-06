#!/usr/bin/env python3
"""Load the visitor-visible catalog into Qdrant. Run after the catalog changes: python scripts/index_catalog.py

Needs SLUICE_DATABASE_URL and SLUICE_QDRANT_URL (SLUICE_QDRANT_COLLECTION, SLUICE_QDRANT_API_KEY optional). Uses the LiteLLM embedding route
when SLUICE_LLM_GATEWAY_URL and SLUICE_LLM_GATEWAY_KEY are set, otherwise the local hashing embedder. The collection must be
searched with the same embedder it was built with, so change both together."""
import os
import sys

from sluice_agents import index_catalog
from sluice_ai_gateway import embedder_from_env
from sluice_database import catalog
from sluice_database.engine import make_engine


def main() -> int:
    url = os.environ.get("SLUICE_QDRANT_URL")
    if not url or not os.environ.get("SLUICE_DATABASE_URL"):
        print("set SLUICE_DATABASE_URL and SLUICE_QDRANT_URL", file=sys.stderr)
        return 2
    with make_engine(os.environ["SLUICE_DATABASE_URL"]).connect() as c:
        entries = catalog.visitor_entries(c)
    n = index_catalog(url, os.environ.get("SLUICE_QDRANT_COLLECTION", "catalog"), embedder_from_env(dict(os.environ)), entries,
                      api_key=os.environ.get("SLUICE_QDRANT_API_KEY"))
    print(f"indexed {n} catalog entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
