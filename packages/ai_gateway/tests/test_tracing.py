import sys
import types

from sluice_ai_gateway import LLMGateway, StubBackend, tracer_from_env
from sluice_ai_gateway.tracing import NoopTracer


def test_no_keys_means_no_tracing(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert isinstance(tracer_from_env(), NoopTracer)


def test_a_broken_langfuse_setup_turns_tracing_off_instead_of_failing(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setitem(sys.modules, "langfuse", None)         # import fails
    assert isinstance(tracer_from_env(), NoopTracer)


def test_with_langfuse_every_model_call_is_a_span_and_errors_carry_only_the_class(monkeypatch):
    events = []

    class Span:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def update(self, **kw): events.append(("update", kw))

    class Client:
        def start_as_current_span(self, name, metadata):
            events.append(("span", name, metadata))
            return Span()

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setitem(sys.modules, "langfuse", types.SimpleNamespace(Langfuse=Client))
    tracer = tracer_from_env()
    assert not isinstance(tracer, NoopTracer)
    gw = LLMGateway(StubBackend({"answer": ['{"x": 1}']}), tracer=tracer)
    from pydantic import BaseModel

    class Out(BaseModel):
        x: int
    gw.generate("answer", [{"role": "user", "content": "secret question"}], Out)
    assert events == [("span", "llm.call", {"route": "answer"})]              # the prompt is never attached
    try:
        with tracer.span("boom"):
            raise KeyError("patient 42")
    except KeyError:
        pass
    assert ("update", {"level": "ERROR", "status_message": "KeyError"}) in events
    assert "patient 42" not in str(events)
