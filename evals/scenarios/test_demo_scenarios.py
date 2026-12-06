"""Demo scenarios that need no database. Scenarios 2, 3, 6, 7 and 10 run end to end in apps/api/tests/test_flows.py.
Run all ten with:  pytest -k scenario"""
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from sluice_agents import KeywordCatalogSearch, VisitorAssistant
from sluice_ai_gateway import LLMGateway, StubBackend, load_catalog
from sluice_contracts.views import ViewColumn, ViewDefinition
from sluice_risk_scoring import build_report, rule_checks
from sluice_sql_firewall import Allowed, check_sql
from sluice_view_builder import ColumnMeta, build_sql, validate_definition

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 30, 12)
IDS = dict(schema_version="v1", user_id=None, query_id="q", role="visitor", scope="catalog", view_id=None)


def test_scenario_1_explore_the_catalog():
    entries = [{"type": "table", "id": "t1", "label": "influenza_samples", "text": "Influenza surveillance samples by year"}]
    plan = json.dumps({**IDS, "action": "visitor_answer", "sub_agents": ["retrieval"], "tool_access": [], "user_query": "x", "targets": [], "clarify_reason": None})
    ans = json.dumps({**IDS, "message": "influenza_samples holds surveillance samples by year.", "follow_up_question": None, "needs_confirmation": False,
                      "source_query_ids": [], "sources": [{"type": "table", "id": "t1", "label": "influenza_samples"}]})
    a = VisitorAssistant(LLMGateway(StubBackend({"planner": [plan], "answer": [ans]})),
                         load_catalog(ROOT / "infra" / "litellm" / "agent_catalog.yaml"), KeywordCatalogSearch(entries))
    assert a.ask("What influenza surveillance samples do you have?").sources[0].label == "influenza_samples"


def test_scenario_4_a_request_that_does_not_add_up():
    facts = dict(user_id=uuid4(), email="anon@mailinator.com", email_verified=False, affiliation_org=None, orcid=None,
                 person_role=None, tiers=[3, 3, 2])
    # Verification is a placeholder for now, so what catches this request is the text agent: vague, inconsistent answers.
    from sluice_contracts.access import TextAssessment, TextDimension
    bad = TextDimension(score=0.1, reason="Generic and unrelated to the datasets asked for.")
    checks = rule_checks(uuid4(), facts, TextAssessment(interest_to_intent=bad, text_consistency=bad, text_specificity=bad))
    r = build_report(uuid4(), "rules-v1", uuid4(), checks)
    assert r.band == "high" and r.suggested_action == "hold_or_reduce" and r.confidence in ("low", "medium", "high")
    # and without the text agent the report says plainly what was not checked
    unchecked = build_report(uuid4(), "rules-v1", uuid4(), rule_checks(uuid4(), facts))
    assert unchecked.missing_items, "the report must say what was not checked"


def test_scenario_5_build_a_view():
    t, c_ok, c_sens = uuid4(), uuid4(), uuid4()
    cols = {c_ok: ColumnMeta(c_ok, t, "samples", "species", 1), c_sens: ColumnMeta(c_sens, t, "samples", "patient_name", 3)}
    d = ViewDefinition(tables=[t], columns=[ViewColumn(column_id=c_ok), ViewColumn(column_id=c_sens, justification="needed to link cohorts")], row_limit=50)
    validate_definition(d, cols, {t}, 100)
    check_sql(build_sql(d, cols), Allowed({"samples": frozenset({"species", "patient_name"})}), 50)


def test_scenario_8_drift_is_caught():
    """Drift design section 9: a mild flag, then a view change inside the window, then a sensitive cell outside the map."""
    from sluice_monitoring import Position, advance, session_rules, view_rules
    inside = Position("core", "low", "necessary", True, False, False)
    assert session_rules(inside) == []
    s2 = Position("adjacent", "elevated", "not_necessary", False, False, True)
    state = advance(None, None, [r for r in session_rules(s2) if r != "R1"])
    assert state[:2] == ("monitoring", "mild")
    state = advance(state[0], state[1], view_rules(3, 0, True))
    assert state[:2] == ("in_review", "medium")
    state = advance(state[0], state[1], session_rules(Position("outside", "elevated", None, True, True, False)))
    assert state[:2] == ("in_review", "high")


def test_scenario_9_two_researchers_collude():
    """Collusion design 4.7 and 9: three accounts split one risky combination, and one of them relays terms from another."""
    from sluice_monitoring import collusion as C
    own = [C.footprint(cells, 3) for cells in ([("key", 1), ("zip", 2)], [("key", 1), ("dx", 2)], [("key", 1), ("birth", 2)])]
    union = C.footprint([("key", 1), ("zip", 2), ("dx", 2), ("birth", 2)], 3)
    assert [f["band"] for f in own] == ["elevated"] * 3 and union["band"] == "high"
    breach = C.is_breach(union["band"], [f["band"] for f in own])
    edge = C.edge_state({"relay": "strong", "footprint": "hard"})
    assert breach and edge["strong"] and edge["hard"]
    level, rules = C.evaluate(C.GroupEvidence(strong_relay=True, breach=True, families=frozenset({"relay", "footprint"})), None)
    assert level == "high" and {"C1", "C3", "C4", "C5"} == set(rules)
