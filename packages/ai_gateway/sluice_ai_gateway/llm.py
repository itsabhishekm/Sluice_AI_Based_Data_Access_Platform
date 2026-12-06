"""LLM gateway: one entry point for every model call (planner, sub agents, guardrails, explainers, detectors).

- A route name (not a provider model) is what callers pass; routes and fallbacks live in infra/litellm/llm_gateway.yaml.
- Output is validated against a Pydantic model; one retry with the validation error fed back, then fail.
- Provider failures walk the route's fallback list, then raise SluiceError("upstream_unavailable").
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError
from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger

from .tracing import NoopTracer, Tracer

T = TypeVar("T", bound=BaseModel)
log = get_logger("gateway")

# Same pairs as router_settings.fallbacks in infra/litellm/llm_gateway.yaml. `embedding` has none on purpose.
ROUTE_FALLBACKS: dict[str, list[str]] = {r: [f"{r}-fallback"] for r in (
    "planner", "sql", "answer", "guardrail", "intent", "map_builder", "necessity", "explainer", "copilot")}


def make_gateway(url: str, key: str, tracer: Tracer | None = None) -> "LLMGateway":
    return LLMGateway(LiteLLMBackend(url, key), fallbacks=ROUTE_FALLBACKS, tracer=tracer)


@dataclass
class LLMResult:
    parsed: BaseModel
    route: str
    attempts: int
    raw: str = ""


class Backend(Protocol):
    def complete(self, route: str, messages: list[dict], json_schema: dict | None) -> str: ...


class ProviderError(Exception):
    pass


@dataclass
class StubBackend:
    """Deterministic backend for tests and demos. `script` maps route -> list of replies or exceptions, consumed in order."""
    script: dict[str, list[Any]] = field(default_factory=dict)
    calls: list[tuple[str, list[dict]]] = field(default_factory=list)

    def complete(self, route, messages, json_schema):
        self.calls.append((route, messages))
        queue = self.script.get(route)
        if not queue:
            raise ProviderError(f"no scripted reply for route {route!r}")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class LiteLLMBackend:
    """Talks to the LiteLLM proxy (the LLM gateway process), the only holder of provider keys."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0):
        self.base_url, self.api_key, self.timeout = base_url, api_key, timeout

    def complete(self, route, messages, json_schema):
        from openai import OpenAI  # lazy import; the proxy speaks the OpenAI protocol

        client = OpenAI(base_url=self.base_url, api_key=self.api_key, timeout=self.timeout)
        kwargs: dict[str, Any] = {}
        if json_schema:
            kwargs["response_format"] = {"type": "json_schema", "json_schema": json_schema}
        try:
            r = client.chat.completions.create(model=route, messages=messages, **kwargs)
        except Exception as e:  # noqa: BLE001 - any transport/provider error is a ProviderError
            raise ProviderError(str(e)) from e
        return r.choices[0].message.content or ""


def _json_text(raw: str) -> str:
    """Models sometimes wrap JSON in a code fence or a sentence. Keep only the outermost object."""
    t = raw.strip()
    a, b = t.find("{"), t.rfind("}")
    return t[a:b + 1] if 0 <= a < b else t


class LLMGateway:
    def __init__(self, backend: Backend, fallbacks: dict[str, list[str]] | None = None, tracer: Tracer | None = None):
        self.backend, self.fallbacks = backend, fallbacks or {}
        self.tracer = tracer or NoopTracer()

    def _raw(self, route: str, messages: list[dict], schema: dict | None) -> tuple[str, str]:
        last: Exception | None = None
        for r in [route, *self.fallbacks.get(route, [])]:
            try:
                with self.tracer.span("llm.call", route=r):
                    out = self.backend.complete(r, messages, schema), r
                log.model(r, "model answered" + (f" (fallback for {route})" if r != route else ""), messages=len(messages))
                return out
            except ProviderError as e:
                last = e
                log.warn("model route failed", route=r, reason=str(e)[:120], next=(self.fallbacks.get(route, []) + [None])[0] if r == route else None)
        log.error("no route could serve the call", route=route)
        raise SluiceError("upstream_unavailable", "the model gateway could not serve this call",
                       {"route": route, "reason": str(last)})

    def generate(self, route: str, messages: list[dict], output: type[T], json_schema: dict | None = None,
                 validate: Callable[[T], None] | None = None) -> LLMResult:
        """Call a route and return output validated as `output`. `validate` adds checks (e.g. against the agent catalog)."""
        msgs = list(messages)
        err = ""
        # Tell the model the exact shape it must reply in, from the same Pydantic class that will validate the reply.
        schema = json_schema or {"name": output.__name__, "schema": output.model_json_schema(), "strict": False}
        for attempt in (1, 2):
            raw, used = self._raw(route, msgs, schema)
            try:
                parsed = output.model_validate_json(_json_text(raw))
                if validate:
                    validate(parsed)
                log.step("model output accepted", route=used, attempts=attempt)
                return LLMResult(parsed=parsed, route=used, attempts=attempt, raw=raw)
            except (ValidationError, ValueError) as e:
                err = str(e)
                log.decision("model output rejected" + (": retrying once with the error fed back" if attempt == 1 else ": giving up"),
                             route=route, attempt=attempt, reason=err[:120])
                msgs = [*messages, {"role": "assistant", "content": raw},
                        {"role": "user", "content": f"Your reply was invalid: {err[:500]}. Reply again with valid JSON only."}]
        raise SluiceError("upstream_unavailable", "the model returned invalid output twice", {"route": route, "reason": err[:300]})
