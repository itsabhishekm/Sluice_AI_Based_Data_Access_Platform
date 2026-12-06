import json
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sluice_contracts import JSON_SCHEMAS, load_json_schema
from sluice_contracts.access import CheckResult, RiskReport
from sluice_contracts.chat import PlannerOutput, SqlOutput
from sluice_contracts.common import ErrorResponse
from sluice_contracts.events import EventTopic, validate_payload
from sluice_contracts.views import ViewColumn, ViewDefinition


def test_error_shape_matches_part_2():
    body = ErrorResponse(error={"code": "stale_etag", "message": "changed", "request_id": "t1"})
    assert body.model_dump() == {"error": {"code": "stale_etag", "message": "changed", "detail": {}, "request_id": "t1"}}


def test_every_strict_json_schema_loads_and_is_closed():
    for name in JSON_SCHEMAS:
        s = load_json_schema(name)
        assert s["name"] == name and s["strict"] is True
        assert s["schema"]["additionalProperties"] is False
        assert set(s["schema"]["required"]) == set(s["schema"]["properties"])


def test_unknown_json_schema_raises():
    with pytest.raises(KeyError):
        load_json_schema("nope")


def ids(**extra):
    return dict(schema_version="v1", user_id=None, query_id="q1", role="visitor", scope="catalog", view_id=None, **extra)


def test_planner_output_rejects_the_old_tier_id_and_unknown_actions():
    ok = PlannerOutput(**ids(action="retrieve", sub_agents=["retrieval"], tool_access=[], user_query="x", targets=[], clarify_reason=None))
    assert ok.role == "visitor"
    with pytest.raises(ValidationError):
        PlannerOutput(**ids(action="drop_tables", sub_agents=[], tool_access=[], user_query="x", targets=[], clarify_reason=None))


def test_create_table_is_no_longer_a_statement_type():
    with pytest.raises(ValidationError):
        SqlOutput(**ids(agent_id="a", subquery_id="s", sql="create table t()", statement_type="create_table"))


def test_event_payloads_are_ids_only():
    uid = str(uuid4())
    assert validate_payload(EventTopic.REQUEST_SUBMITTED, {"request_id": str(uuid4()), "user_id": uid})
    with pytest.raises(ValidationError):
        validate_payload("request.submitted", {"request_id": str(uuid4()), "user_id": uid, "research_purpose": "free text"})
    with pytest.raises(ValueError):
        validate_payload("request.exploded", {})


def test_risk_report_band_and_index_bounds():
    base = dict(request_id=uuid4(), rubric_version="r1", weight_set_id=uuid4(),
                components=dict(consistency=.5, verification=.5, exposure=.5, specificity=.5),
                risk_index=40, band="medium", confidence="high", top_findings=[], suggested_action="approve_standard")
    assert RiskReport(**base)
    with pytest.raises(ValidationError):
        RiskReport(**{**base, "risk_index": 140})
    with pytest.raises(ValidationError):
        RiskReport(**{**base, "band": "extreme"})


def test_check_result_score_bounds():
    with pytest.raises(ValidationError):
        CheckResult(request_id=uuid4(), check_key="duplication", component="specificity", status="scored", score=1.5, method="rule")


def test_view_definition_hash_ignores_order():
    t1, t2, c1, c2 = (uuid4() for _ in range(4))
    a = ViewDefinition(tables=[t1, t2], columns=[ViewColumn(column_id=c1), ViewColumn(column_id=c2)], row_limit=100)
    b = ViewDefinition(tables=[t2, t1], columns=[ViewColumn(column_id=c2), ViewColumn(column_id=c1)], row_limit=100)
    c = ViewDefinition(tables=[t2, t1], columns=[ViewColumn(column_id=c2), ViewColumn(column_id=c1)], row_limit=200)
    assert a.def_hash() == b.def_hash() != c.def_hash()
    assert json.loads(json.dumps(a.canonical()))
