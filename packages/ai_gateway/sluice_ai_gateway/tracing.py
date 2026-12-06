"""Tracer protocol. Langfuse is imported only when asked for, so tests and local runs need no keys."""
import logging
import os
from contextlib import contextmanager
from typing import Any, Protocol


class Tracer(Protocol):
    def span(self, name: str, **attrs: Any): ...


class NoopTracer:
    @contextmanager
    def span(self, name: str, **attrs: Any):
        yield {"name": name, **attrs}


def langfuse_tracer() -> Tracer:
    from langfuse import Langfuse  # lazy: only when Langfuse is configured

    client = Langfuse()

    class _LF:
        @contextmanager
        def span(self, name: str, **attrs: Any):
            s = client.start_as_current_span(name=name, metadata=attrs)
            with s as span:
                try:
                    yield span
                except Exception as e:
                    span.update(level="ERROR", status_message=type(e).__name__)   # the class only: messages can quote user text
                    raise
    return _LF()


log = logging.getLogger("sluice.tracing")


def tracer_from_env() -> Tracer:
    """Langfuse when its keys are set, otherwise a no-op. A broken Langfuse setup must never take the platform down,
    so an import or start-up failure is logged and tracing stays off."""
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return NoopTracer()
    try:
        return langfuse_tracer()
    except Exception as e:  # noqa: BLE001
        log.warning("Langfuse is configured but could not start (%s); tracing is off", e)
        return NoopTracer()
