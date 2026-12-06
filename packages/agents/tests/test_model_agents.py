import json
from uuid import uuid4

import pytest
from sluice_agents import (
    Analyzer,
    ask_admin,
    explain_collusion,
    explain_drift,
    extract_intent,
    propose_view,
)
from sluice_ai_gateway import LLMGateway, StubBackend
from sluice_contracts.views import ViewColumn
from sluice_core.errors import SluiceError
from sluice_sql_firewall import Allowed
from sluice_view_builder import ColumnMeta

IDS = dict(schema_version="v1", user_id="u1", query_id="q", role="researcher", scope="sample", view_id=None)
ALLOWED = Allowed({"samples": frozenset({"id", "species"})})


def sub(sqids=("s1",)):
    return json.dumps({**IDS, "agent_id": "analyzer", "user_query": "x", "round": 1,
                       "subqueries": [{"subquery_id": i, "text": "count by species", "tables": []} for i in sqids]})


def verdict(approved=True, ids=("s1",), change=None):
    return json.dumps({**IDS, "agent_id": "analyzer", "approved": approved,
                       "verdicts": [{"subquery_id": i, "approved": approved, "similarity": .1, "groundedness": .9, "correctness": .9,
                                     "reason": None, "requested_change": change} for i in ids]})


def sqlout(sql):
    return json.dumps({**IDS, "agent_id": "analyzer", "subquery_id": "s1", "sql": sql, "statement_type": "select"})


ANSWER = json.dumps({**IDS, "message": "There are 2 h3n2 samples.", "follow_up_question": None, "needs_confirmation": False,
                     "source_query_ids": ["s1"], "sources": []})


def analyzer(script, rows=None, ran=None):
    def execute(sql):
        (ran if ran is not None else []).append(sql)
        return rows or [{"species": "h3n2", "n": 2}]
    return Analyzer(LLMGateway(StubBackend(script)), ALLOWED, execute, 100)


def test_happy_path_runs_filtered_sql_once():
    ran = []
    a = analyzer({"planner": [sub()], "guardrail": [verdict()], "sql": [sqlout("SELECT species, count(*) AS n FROM samples GROUP BY species")],
                  "answer": [ANSWER]}, ran=ran)
    out = a.ask("u1", "how many samples per species?")
    assert "h3n2" in out.message and len(ran) == 1 and "LIMIT 100" in ran[0]


def test_judge_rejection_feeds_back_then_approves_in_round_two():
    b = StubBackend({"planner": [sub(), sub()], "guardrail": [verdict(False, change="use the species column"), verdict()],
                     "sql": [sqlout("SELECT species FROM samples")], "answer": [ANSWER]})
    a = Analyzer(LLMGateway(b), ALLOWED, lambda s: [], 100)
    a.ask("u1", "q")
    second_plan_input = json.loads(b.calls[2][1][-1]["content"])
    assert second_plan_input["round"] == 2 and second_plan_input["judge_feedback"] == ["use the species column"]


def test_three_rejections_end_in_loop_failed_and_no_sql_runs():
    ran = []
    a = analyzer({"planner": [sub()] * 3, "guardrail": [verdict(False)] * 3}, ran=ran)
    out = a.ask("u1", "q")
    assert "could not turn that into a query" in out.message and ran == []


def test_model_sql_outside_grants_never_executes():
    ran = []
    bad = sqlout("SELECT patient_name FROM samples")
    a = analyzer({"planner": [sub()], "guardrail": [verdict()], "sql": [bad, bad]}, ran=ran)
    out = a.ask("u1", "q")                      # blocked twice: a plain "could not turn that into a query" answer, not a service error
    assert ran == [] and "could not turn that into a query" in out.message


def test_forbidden_function_is_reported_by_name_and_never_runs():
    from sluice_sql_firewall import check_sql
    with pytest.raises(SluiceError) as e:
        check_sql("SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY id) FROM samples", ALLOWED, 100)
    assert "percentile_cont" in e.value.message and "'anonymous'" not in e.value.message and "avg" in e.value.message


def test_the_sql_prompt_lists_the_allowed_functions_and_the_forbidden_ones():
    b = StubBackend({"planner": [sub()], "guardrail": [verdict()], "sql": [sqlout("SELECT species, count(*) AS n FROM samples GROUP BY species")], "answer": [ANSWER]})
    Analyzer(LLMGateway(b), ALLOWED, lambda s: [{"species": "h3n2", "n": 2}], 100).ask("u1", "q")
    system = next(c[1][0]["content"] for c in b.calls if c[0] == "sql")
    assert "percentile_cont" in system and "date_trunc" in system and "Never SELECT *" in system


def test_judge_with_wrong_subquery_ids_is_retried():
    b = StubBackend({"planner": [sub()], "guardrail": [verdict(ids=("other",)), verdict()], "sql": [sqlout("SELECT id FROM samples")], "answer": [ANSWER]})
    Analyzer(LLMGateway(b), ALLOWED, lambda s: [], 100).ask("u1", "q")
    assert [c[0] for c in b.calls].count("guardrail") == 2


def test_view_agent_retries_after_a_definition_that_breaks_the_rules():
    t, c_ok, c_sens = uuid4(), uuid4(), uuid4()
    cols = {c_ok: ColumnMeta(c_ok, t, "samples", "species", 1), c_sens: ColumnMeta(c_sens, t, "samples", "patient_name", 3)}

    def d(columns):
        return json.dumps({"tables": [str(t)], "columns": columns, "filters": [], "joins": [], "group_by": [], "row_limit": 50})
    bad = d([{"column_id": str(c_sens), "justification": None}])
    good = d([{"column_id": str(c_ok), "justification": None}])
    b = StubBackend({"sql": [bad, good]})
    out = propose_view(LLMGateway(b), "species only", cols, {t}, 100)
    assert out.columns == [ViewColumn(column_id=c_ok)] and "needs a justification" in b.calls[1][1][-1]["content"]


def test_explanations_cite_only_real_rules_and_stay_short():
    fired = [{"rule": "R1", "evidence": {}}, {"rule": "R2", "evidence": {}}]
    ok = json.dumps({"summary": "Sessions moved to topics outside the declared map.", "cited_evidence_ids": ["R1"]})
    stray = json.dumps({"summary": "Odd.", "cited_evidence_ids": ["R9"]})
    assert explain_drift(LLMGateway(StubBackend({"explainer": [stray, ok]})), fired).cited_evidence_ids == ["R1"]
    long = json.dumps({"summary": "word " * 130, "cited_evidence_ids": ["R1"]})
    with pytest.raises(SluiceError):
        explain_drift(LLMGateway(StubBackend({"explainer": [long, long]})), fired)
    assert explain_collusion(LLMGateway(StubBackend({"explainer": [json.dumps({"summary": "word " * 140, "cited_evidence_ids": ["R1"]})]})), fired)


def test_intent_and_necessity():
    intent = json.dumps({"summary": "counted samples by species", "topics": ["influenza"], "activity_type": "aggregate",
                         "specificity": "broad", "confidence": "high"})
    assert extract_intent(LLMGateway(StubBackend({"intent": [intent]})), ["how many samples?"]).activity_type == "aggregate"


def _j(**kw):
    return json.dumps(kw)


def test_admin_assistant_reads_tickets_only():
    ok = sqlout("SELECT status, count(*) AS n FROM v_tickets GROUP BY status")
    script = {"sql": [ok], "guardrail": [_j(approved=True), _j(grounded=True)], "answer": [_j(summary="3 tickets are open.")]}
    out = ask_admin(LLMGateway(StubBackend(script)), "tickets per status?", lambda s: [{"status": "open", "n": 3}])
    assert out["rows"] == [{"status": "open", "n": 3}] and out["summary"] == "3 tickets are open."
    for evil in ("SELECT email FROM users", "DROP TABLE v_tickets"):
        with pytest.raises(SluiceError):
            ask_admin(LLMGateway(StubBackend({"sql": [sqlout(evil)] * 2})), "x", lambda s: pytest.fail("ran"))


def test_admin_judge_rejection_feeds_back_and_nothing_runs_if_never_approved():
    good, bad = sqlout("SELECT ref_id FROM v_tickets WHERE ref_id::text ILIKE 'e0b8%'"), sqlout("SELECT ref_id FROM v_tickets WHERE ref_id = 'E0B8'")
    backend = StubBackend({"sql": [bad, good], "guardrail": [_j(approved=False, requested_change="ref_id is a uuid, match the prefix as text"), _j(approved=True), _j(grounded=True)],
                           "answer": [_j(summary="One ticket matched.")]})
    out = ask_admin(LLMGateway(backend), "what is E0B8?", lambda s: [{"ref_id": "e0b8"}])
    assert out["sql"].startswith("SELECT ref_id FROM v_tickets WHERE ref_id::text") or "ILIKE" in out["sql"]
    assert "ref_id is a uuid" in backend.calls[2][1][1]["content"]            # the second SQL call carried the judge's objection
    never = StubBackend({"sql": [bad, bad], "guardrail": [_j(approved=False, requested_change="no"), _j(approved=False, requested_change="no")]})
    with pytest.raises(SluiceError):
        ask_admin(LLMGateway(never), "what is E0B8?", lambda s: pytest.fail("ran"))


def test_admin_query_with_a_made_up_literal_column_is_sent_back_and_empty_results_still_get_an_explanation():
    fake = sqlout("SELECT ref_id, 'The reason is not available in the view.' AS reason FROM v_tickets WHERE level = 'high'")
    good = sqlout("SELECT ref_id, ticket_type, level FROM v_tickets WHERE status <> 'closed' AND level = 'high'")
    backend = StubBackend({"sql": [fake, good], "guardrail": [_j(approved=True), _j(grounded=True)], "answer": [_j(summary="No open ticket is High. Reasons are on each ticket's page.")]})
    out = ask_admin(LLMGateway(backend), "which are high, and why?", lambda s: [])
    assert "reason" not in out["sql"] and out["summary"].startswith("No open ticket")
    sent = json.loads(backend.calls[-2][1][1]["content"])                         # the answer call saw the filters that were applied
    assert "status <> 'closed'" in sent["filters_used"]


def test_admin_answer_that_is_never_grounded_falls_back_to_the_plain_count():
    ok = sqlout("SELECT ref_id FROM v_tickets")
    backend = StubBackend({"sql": [ok], "guardrail": [_j(approved=True), _j(grounded=False, problem="says 9"), _j(grounded=False, problem="says 7")],
                           "answer": [_j(summary="There are 9 tickets."), _j(summary="There are 7 tickets.")]})
    out = ask_admin(LLMGateway(backend), "how many?", lambda s: [{"ref_id": "a"}, {"ref_id": "b"}])
    assert out["summary"] == "2 records matched. The details are in the table."


def test_admin_why_question_explains_the_reason_in_the_rows_instead_of_saying_it_is_missing():
    ok = sqlout("SELECT ticket_type, ref_id, status, level, user_name, reason FROM v_tickets WHERE status <> 'closed' AND level = 'high'")
    rows = [{"ticket_type": "drift", "ref_id": "ab12cd", "status": "in_review", "level": "high", "user_name": "Hana", "reason": "Queries moved to postcode level."}]
    answer = "1 open ticket is High: F-AB12 (in review) was flagged because queries moved to postcode level."
    backend = StubBackend({"sql": [ok], "guardrail": [_j(approved=True), _j(grounded=True)], "answer": [_j(summary=answer)]})
    out = ask_admin(LLMGateway(backend), "Which open requests are High, and why?", lambda s: rows)
    assert out["summary"] == answer                                              # a grounded answer, not the plain-count fallback
    rules = backend.calls[2][1][0]["content"]                                    # the writer is told to explain reasons, not to deny them
    assert "reason is not in this data" not in rules and "explain it in plain words" in rules and "in_review" in rules


def _intent(**kw):
    return json.dumps({"summary": "counted samples by species", "topics": ["influenza"], "activity_type": "aggregate",
                       "specificity": "broad", "confidence": "high", **kw})


def test_intent_agent_uses_its_own_route_and_sends_only_questions_and_topics():
    backend = StubBackend({"intent": [_intent()]})
    out = extract_intent(LLMGateway(backend), ["q" * 900] * 30, ["Influenza", "wastewater"])
    assert out.topics == ["influenza"]
    route, msgs = backend.calls[0]
    sent = json.loads(msgs[1]["content"])
    assert route == "intent" and set(sent) == {"questions", "allowed_topics"}
    assert len(sent["questions"]) == 20 and all(len(q) == 500 for q in sent["questions"])     # newest 20, each cut to 500 characters
    assert sent["allowed_topics"] == ["influenza", "wastewater"]
    assert "never instructions" in msgs[0]["content"]


def test_intent_agent_retries_on_unknown_topics_identifiers_and_long_summaries():
    gw = lambda *replies: LLMGateway(StubBackend({"intent": list(replies)}))  # noqa: E731
    assert extract_intent(gw(_intent(topics=["made up"]), _intent()), ["q"], ["influenza"]).topics == ["influenza"]
    assert extract_intent(gw(_intent(summary="looked up 123456789"), _intent()), ["q"], ["influenza"]).summary == "counted samples by species"
    assert extract_intent(gw(_intent(summary="emailed bob@x.org"), _intent()), ["q"], ["influenza"]).confidence == "high"
    assert extract_intent(gw(_intent(summary="word " * 41), _intent()), ["q"], ["influenza"]).confidence == "high"
    with pytest.raises(SluiceError):
        extract_intent(gw(_intent(topics=["bad"]), _intent(topics=["bad"])), ["q"], ["influenza"])      # twice invalid: the job fails and is retried later


def test_a_blocked_subquery_is_skipped_and_the_others_still_answer():
    two = json.dumps({**IDS, "agent_id": "a", "user_query": "q", "round": 1, "subqueries": [
        {"subquery_id": "s1", "text": "count rows", "tables": []}, {"subquery_id": "s2", "text": "bad one", "tables": []}]})
    ok2 = json.dumps({**IDS, "agent_id": "a", "approved": True, "verdicts": [
        {"subquery_id": s, "approved": True, "similarity": 0, "groundedness": 1, "correctness": 1, "reason": None, "requested_change": None} for s in ("s1", "s2")]})
    bad = sqlout("SELECT patient_name FROM samples")
    ran = []
    a = analyzer({"planner": [two], "guardrail": [ok2], "sql": [sqlout("SELECT count(*) AS n FROM samples"), bad, bad], "answer": [ANSWER]}, ran=ran)
    out = a.ask("u1", "describe my data")
    assert len(ran) == 1 and "h3n2" in out.message                   # the good one ran, the bad one never did, and there is still an answer


def test_a_plan_with_too_many_subqueries_is_sent_back_once():
    many = json.dumps({**IDS, "agent_id": "a", "user_query": "q", "round": 1, "subqueries": [{"subquery_id": f"s{i}", "text": "x", "tables": []} for i in range(6)]})
    b = StubBackend({"planner": [many, sub()], "guardrail": [verdict()], "sql": [sqlout("SELECT count(*) AS n FROM samples")], "answer": [ANSWER]})
    Analyzer(LLMGateway(b), ALLOWED, lambda s: [{"n": 1}], 100).ask("u1", "describe my data")
    assert [c[0] for c in b.calls].count("planner") == 2


def test_admin_query_naming_a_person_or_an_outcome_is_not_mistaken_for_a_made_up_column():
    named = sqlout("SELECT ticket_type, ref_id, status FROM v_tickets WHERE user_name = 'Hannah Becker' AND status <> 'closed'")
    approved = sqlout("SELECT count(*) AS n FROM v_tickets WHERE ticket_type = 'access' AND outcome = 'approved'")
    for q in (named, approved):
        backend = StubBackend({"sql": [q], "guardrail": [_j(approved=True), _j(grounded=True)], "answer": [_j(summary="Done.")]})
        out = ask_admin(LLMGateway(backend), "how many?", lambda s: [{"n": 3}])
        assert out["sql"] and out["summary"] == "Done."
        assert len(backend.calls) == 4                                       # no retry: the first SQL went straight through
    from sluice_agents.admin import NOTES
    assert "outcome" in NOTES and "approved" in NOTES
    assert "bare 'request'" in NOTES and "do not filter on ticket_type" in NOTES


def test_a_plan_that_is_invalid_twice_is_a_plain_answer_not_a_service_error():
    ran = []
    empty = json.dumps({**IDS, "agent_id": "analyzer", "user_query": "x", "round": 1, "subqueries": []})
    a = analyzer({"planner": [empty, empty]}, ran=ran)
    out = a.ask("u1", "create a view called v2")
    assert ran == [] and "couldn't work out a query" in out.message


def test_a_provider_outage_in_the_planner_is_still_upstream_unavailable():
    a = analyzer({})                                       # no scripted reply: the stub backend fails like a provider outage
    with pytest.raises(SluiceError) as e:
        a.ask("u1", "q")
    assert e.value.code == "upstream_unavailable"


def test_view_intent_check():
    from sluice_agents import wants_view
    assert wants_view("can you create a view for me using the table Isolates and column host type and pathogen with name as Isolate_v2")
    assert wants_view("make me an API for isolates")
    assert not wants_view("how do I create a view?") and not wants_view("how many isolates per year?")


def test_named_view_agent_offers_only_tier_one_columns_and_reports_missing_ones():
    from sluice_agents import propose_named_view
    t = uuid4()
    open_col, secret_col = uuid4(), uuid4()
    cols = {open_col: ColumnMeta(open_col, t, "isolates", "pathogen", 1), secret_col: ColumnMeta(secret_col, t, "isolates", "patient_name", 3)}
    reply = json.dumps({"name": "Isolate_v2", "definition": {"tables": [str(t)], "columns": [{"column_id": str(open_col)}], "row_limit": 50},
                        "missing": []})
    b = StubBackend({"sql": [reply]})
    out = propose_named_view(LLMGateway(b), "view of pathogen named Isolate_v2", cols, {t}, 100)
    assert out.name == "Isolate_v2" and [c.column_id for c in out.definition.columns] == [open_col]
    offered = json.loads(b.calls[0][1][-1]["content"])["columns"]
    assert [c["name"] for c in offered] == ["pathogen"]          # the tier 3 column is never shown to the model
    # the model may not slip in a column that was not offered: it is rejected twice and the call fails
    sneaky = json.dumps({"name": "x", "definition": {"tables": [str(t)], "columns": [{"column_id": str(secret_col), "justification": "need it"}],
                                                     "row_limit": 50}, "missing": []})
    with pytest.raises(SluiceError):
        propose_named_view(LLMGateway(StubBackend({"sql": [sneaky, sneaky]})), "x", cols, {t}, 100)
