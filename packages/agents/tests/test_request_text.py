import json

import pytest
from sluice_agents import assess_request_text
from sluice_ai_gateway import LLMGateway, StubBackend
from sluice_core.errors import SluiceError

ANSWERS = {"interest": "Wastewater surveillance of influenza", "why": "I need weekly viral load counts by plant",
           "purpose": "Estimate seasonal flu trends for my thesis", "goal": "thesis", "goal_detail": "Chapter 3 compares 2023 and 2024 seasons"}
DATASETS = [{"name": "wastewater", "description": "weekly plant samples"}]


def reply(quote=None, score=0.8):
    d = {"score": score, "reason": "Clear link.", "quote": quote}
    return json.dumps({"interest_to_intent": d, "text_consistency": d, "text_specificity": d})


def test_scores_come_back_and_the_model_never_sees_identity_fields():
    b = StubBackend({"profiler": [reply("weekly viral load counts by plant")]})
    a = assess_request_text(LLMGateway(b), {**ANSWERS, "email": "x@y.org", "orcid": "0000"}, DATASETS)
    assert a.interest_to_intent.score == 0.8 and a.text_specificity.quote == "weekly viral load counts by plant"
    sent = b.calls[0][1][1]["content"]
    assert "x@y.org" not in sent and "0000" not in sent and "wastewater" in sent


def test_a_quote_the_applicant_did_not_write_is_rejected_then_retried():
    b = StubBackend({"profiler": [reply("a sentence the applicant never wrote"), reply(None)]})
    a = assess_request_text(LLMGateway(b), ANSWERS, DATASETS)
    assert a.text_consistency.quote is None and len(b.calls) == 2


def test_quote_matching_ignores_case_and_spacing():
    b = StubBackend({"profiler": [reply("CHAPTER 3   compares 2023")]})
    assert assess_request_text(LLMGateway(b), ANSWERS, DATASETS).interest_to_intent.quote


def test_scores_outside_zero_to_one_are_refused():
    b = StubBackend({"profiler": [reply(None, 1.7), reply(None, 1.7)]})
    with pytest.raises(SluiceError):
        assess_request_text(LLMGateway(b), ANSWERS, DATASETS)
