import json
from pathlib import Path

import pytest
from pydantic import BaseModel
from sluice_ai_gateway import LLMGateway, StubBackend, load_catalog
from sluice_ai_gateway.agent_catalog import CatalogError
from sluice_ai_gateway.llm import ProviderError
from sluice_core.errors import SluiceError

CATALOG = Path(__file__).resolve().parents[3] / "infra" / "litellm" / "agent_catalog.yaml"


class Out(BaseModel):
    answer: str


def test_valid_output_first_try():
    gw = LLMGateway(StubBackend({"planner": [json.dumps({"answer": "x"})]}))
    r = gw.generate("planner", [{"role": "user", "content": "q"}], Out)
    assert r.parsed.answer == "x" and r.attempts == 1


def test_one_retry_with_error_fed_back_then_ok():
    b = StubBackend({"planner": ["not json", json.dumps({"answer": "y"})]})
    r = LLMGateway(b).generate("planner", [{"role": "user", "content": "q"}], Out)
    assert r.attempts == 2
    assert "invalid" in b.calls[1][1][-1]["content"]


def test_two_invalid_outputs_fail():
    gw = LLMGateway(StubBackend({"planner": ["bad", "worse"]}))
    with pytest.raises(SluiceError) as e:
        gw.generate("planner", [], Out)
    assert e.value.code == "upstream_unavailable"


def test_provider_failure_uses_fallback_route():
    b = StubBackend({"planner": [ProviderError("down")], "planner-fallback": [json.dumps({"answer": "z"})]})
    r = LLMGateway(b, fallbacks={"planner": ["planner-fallback"]}).generate("planner", [], Out)
    assert r.route == "planner-fallback"


def test_all_routes_down_is_upstream_unavailable():
    b = StubBackend({"planner": [ProviderError("down")]})
    with pytest.raises(SluiceError) as e:
        LLMGateway(b).generate("planner", [], Out)
    assert e.value.status == 503


def test_extra_validation_hook_triggers_retry():
    def must_be_ok(o: Out):
        if o.answer != "ok":
            raise ValueError("answer must be ok")
    b = StubBackend({"planner": [json.dumps({"answer": "no"}), json.dumps({"answer": "ok"})]})
    assert LLMGateway(b).generate("planner", [], Out, validate=must_be_ok).attempts == 2


def test_catalog_roles_and_plan_check():
    cat = load_catalog(CATALOG)
    assert cat.allowed_agents("visitor") == ["retrieval"]
    assert "analyzer" in cat.allowed_agents("researcher") and "analyzer" not in cat.allowed_agents("visitor")
    cat.check_plan("researcher", ["analyzer"])
    with pytest.raises(ValueError):
        cat.check_plan("visitor", ["analyzer"])


def test_catalog_validation(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("agents:\n  x: {roles: [wizard]}\n")
    with pytest.raises(CatalogError):
        load_catalog(p)
    p.write_text("agents: {}\n")
    with pytest.raises(CatalogError):
        load_catalog(p)


# ---- embeddings -------------------------------------------------------------------------------------------------

import httpx  # noqa: E402
from sluice_ai_gateway import GatewayEmbedder, HashingEmbedder, embedder_from_env  # noqa: E402


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hashing_embedder_finds_near_copies_not_unrelated_text():
    e = HashingEmbedder()
    a, b, c = e.embed(["count h3n2 samples by region", "count h3n2 samples by region please", "norovirus wastewater schools"])
    assert abs(_cos(a, a) - 1) < 1e-9 and _cos(a, b) > 0.8 and _cos(a, c) < 0.3
    assert e.embed(["same"]) == e.embed(["same"]) and e.embed([""])[0] == [0.0] * e.dim


def test_gateway_embedder_keeps_input_order_and_hides_provider_detail():
    def handler(req: httpx.Request):
        body = req.read().decode()
        assert req.headers["authorization"] == "Bearer k" and '"model":"embedding"' in body.replace(" ", "")
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}]})
    e = GatewayEmbedder("http://gw/", "k", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert e.embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    bad = GatewayEmbedder("http://gw", "k", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="secret provider trace"))))
    with pytest.raises(SluiceError) as err:
        bad.embed(["a"])
    assert err.value.code == "upstream_unavailable" and "secret" not in str(err.value.detail)
    short = GatewayEmbedder("http://gw", "k", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []}))))
    with pytest.raises(SluiceError):
        short.embed(["a"])


def test_embedder_choice_follows_the_environment():
    assert isinstance(embedder_from_env({}), HashingEmbedder)
    assert isinstance(embedder_from_env({"SLUICE_LLM_GATEWAY_URL": "http://g", "SLUICE_LLM_GATEWAY_KEY": "k"}), GatewayEmbedder)


def test_the_reply_format_is_sent_and_fenced_json_is_accepted():
    from pydantic import BaseModel

    class Out(BaseModel):
        n: int

    seen = []

    class Spy:
        def complete(self, route, messages, json_schema):
            seen.append(json_schema)
            return 'Here you go:\n```json\n{"n": 3}\n```'
    r = LLMGateway(Spy()).generate("r", [{"role": "user", "content": "x"}], Out)
    assert r.parsed.n == 3 and r.attempts == 1
    assert seen[0]["name"] == "Out" and seen[0]["schema"]["properties"]["n"]["type"] == "integer"
