"""Shapes that cross a boundary: API errors, events, structured model outputs, view definitions.

This package holds no logic beyond validation. Anything that talks to a database, a model or the
network lives in a package under packages/.
"""
import json
from importlib import resources

JSON_SCHEMAS = ("session_intent", "necessity", "drift_explanation", "shared_purpose", "collusion_explanation")


def load_json_schema(name: str) -> dict:
    """Return a strict JSON schema used for tool-calling, as written in the Structured Outputs Reference."""
    if name not in JSON_SCHEMAS:
        raise KeyError(f"unknown schema {name!r}; known: {', '.join(JSON_SCHEMAS)}")
    return json.loads(resources.files(__package__).joinpath("json", f"{name}.json").read_text(encoding="utf-8"))
