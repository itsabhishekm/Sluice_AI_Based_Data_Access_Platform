"""The server entry point: `uvicorn sluice_api.server:app --app-dir apps/api`.
It builds the fully wired app (database, gateway, catalog, limits) from the environment, so every /v1 route exists.
`sluice_api.main:app` has no wiring and therefore no routes; it is only there for tests that build their own dependencies."""
from .wiring import build_app

app = build_app()
