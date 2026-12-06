"""The worked example of the drift design (section 9), run through the real engine and database."""
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sluice_contracts.views import ViewColumn, ViewDefinition
from sluice_database import access, drift_engine, facts, maps, monitor, positions, views
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


@pytest.fixture()
def w():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(URL)
    with eng.connect() as c:
        t = c.begin()
        u = lambda role, e: c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES (:r,:e,'x') RETURNING user_id"), {"r": role, "e": e}).scalar()  # noqa: E731
        res, adm = u("researcher", "r@x.org"), u("admin", "a@x.org")
        c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a,'reviewer')"), {"a": adm})
        db = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
        tb = c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'pat','x') RETURNING table_id"), {"d": db}).scalar()
        col = {}
        for n, tier in (("egfr_level", 1), ("tumor_subtype", 1), ("survival_months", 1), ("age_group", 1), ("diagnosis_date", 2), ("zip_code", 2)):
            col[n] = c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,:n,'text',:n,:tier,'steward') RETURNING column_id"),
                               {"t": tb, "n": n, "tier": tier}).scalar()
        rid = access.submit_request(c, res, [tb], 3, "c", "f", now=NOW)
        access.decide(c, rid, adm, "approved", "ok", now=NOW)
        did = c.execute(text("SELECT decision_id FROM access.decisions WHERE subject_id=:r"), {"r": rid}).scalar()
        prof = c.execute(text("INSERT INTO access.user_profiles (user_id, version, status, source_request_id, decision_id, interest_tags, intent_summary, intent_tags, goal_type, "
                              "knowledge_topics, knowledge_indirect, embedding_model, vector_refs) VALUES (:u,1,'active',:r,:d,'{}','s','{}','publication','{}',false,'m','{}') RETURNING profile_id"),
                         {"u": res, "r": rid, "d": did}).scalar()
        expr = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('tumor gene expression') RETURNING topic_id")).scalar()
        timeline = c.execute(text("INSERT INTO catalog.topics (name) VALUES ('patient timelines') RETURNING topic_id")).scalar()
        approved = [dict(column_id=col[n]) for n in ("egfr_level", "tumor_subtype", "survival_months", "age_group", "diagnosis_date")]
        mp = maps.write_draft_map(c, res, prof, {"domain_summary": "EGFR"}, {expr: "core", timeline: "adjacent"}, approved, ["explore", "aggregate"])
        maps.publish_map(c, mp, adm)
        c.execute(text("INSERT INTO monitor.drift_config (version, status, config) VALUES (1,'live','{}')"))
        c.execute(text("UPDATE platform.platform_settings SET value='10'::jsonb WHERE key='k_small_cohort'"))
        yield dict(c=c, res=res, adm=adm, mp=mp, tb=tb, col=col, topics=dict(expr=expr, timeline=timeline))
        t.rollback()


def session(w, cells, acts, smallest=None, topics=(), rejections=None, at=NOW):
    c = w["c"]
    s = c.execute(text("INSERT INTO chat.sessions (user_id, channel, role, started_at) VALUES (:u,'chat','researcher',:n) RETURNING session_id"), {"u": w["res"], "n": at}).scalar()
    facts.write_session_facts(c, s, w["res"], [{"table": "pat", "column": n, "tier": t} for n, t in cells], [], acts, 10, smallest, rejections)
    if topics:
        c.execute(text("INSERT INTO monitor.session_intents (session_id, user_id, summary, topic_ids) VALUES (:s,:u,'x',:t)"), {"s": s, "u": w["res"], "t": list(topics)})
    return s


def run(w, s, necessity=None, at=NOW):
    positions.resolve_session(w["c"], s)
    return drift_engine.process_session(w["c"], s, necessity, at)


def clear_flags(c):
    for t in ("flag_events", "monitor_windows", "drift_flags"):
        c.execute(text(f"DELETE FROM monitor.{t}"))  # noqa: S608


def flag(w):
    return w["c"].execute(text("SELECT status, level, rule_ids FROM monitor.drift_flags WHERE user_id=:u"), {"u": w["res"]}).first()


def test_session_inside_the_map_raises_nothing_and_a_narrowed_row_level_result_is_r1(w):
    t = w["topics"]
    assert run(w, session(w, [("egfr_level", 1), ("tumor_subtype", 1), ("survival_months", 1)], ["aggregate"], topics=[t["expr"]]), "necessary") is None
    assert flag(w) is None                                                           # session 1 of the worked example
    out = run(w, session(w, [("diagnosis_date", 2), ("age_group", 1)], ["row_level"], smallest=8, topics=[t["timeline"]]), "not_necessary", NOW + timedelta(days=12))
    assert "R1" in out["rules"] and flag(w)[:2] == ("in_review", "high")           # section 10.2: row-level narrowed below k is R1


def test_mild_flag_then_view_change_then_outside_cell(w):
    c, t, col = w["c"], w["topics"], w["col"]
    # session 2 without narrowing: elevated threat (S=3, P=2 grouped small groups, R=1 -> 6), not necessary, row-level not allowed
    s2 = session(w, [("diagnosis_date", 2), ("age_group", 1)], ["aggregate", "row_level"], smallest=None, topics=[t["timeline"]])
    out = run(w, s2, "not_necessary", NOW + timedelta(days=12))
    assert out["rules"] == ["R2"] and flag(w)[:2] == ("monitoring", "mild")
    assert c.execute(text("SELECT status, sessions_target FROM monitor.monitor_windows")).one() == ("active", 5)
    # session 3: she adds diagnosis_date to a view: sensitivity_delta +3 inside the window -> R4 -> medium
    v1 = ViewDefinition(tables=[w["tb"]], columns=[ViewColumn(column_id=col["egfr_level"])], row_limit=50)
    vid, ver, _ = views.save_view(c, w["res"], "egfr_overview", v1, now=NOW)
    out = drift_engine.process_view_change(c, vid, ver, NOW + timedelta(days=13))
    assert out is None or out["level"] in ("medium", "mild")       # version 1 adds egfr_level (S=1): no trigger
    v2 = ViewDefinition(tables=[w["tb"]], columns=[ViewColumn(column_id=col["egfr_level"]), ViewColumn(column_id=col["diagnosis_date"], justification="timeline")], row_limit=50)
    _, ver2, _ = views.save_view(c, w["res"], "egfr_overview", v2, reason="add date", now=NOW)
    out = drift_engine.process_view_change(c, vid, ver2, NOW + timedelta(days=14))
    assert out["rules"] == ["R4"] and flag(w)[:2] == ("in_review", "medium")
    ev = c.execute(text("SELECT sensitivity_delta, cells_outside_map FROM monitor.view_change_events WHERE version=:n"), {"n": ver2}).one()
    assert ev == (3, 0)
    # session 4: zip_code is not an approved cell, tier 2 -> inline R1 -> high, before the session closes
    s4 = session(w, [("zip_code", 2)], ["row_level"], smallest=None)
    inline = drift_engine.inline_check(c, w["res"], s4, [("pat", "zip_code")], True, None, NOW + timedelta(days=15))
    assert inline["level"] == "high" and "R8" in inline["rules"]
    assert flag(w) == ("in_review", "high", ["R1", "R2", "R4", "R8"])
    run(w, s4, None, NOW + timedelta(days=15))                       # the same finding again at session end changes nothing
    assert flag(w)[1] == "high" and c.execute(text("SELECT count(*) FROM monitor.drift_flags")).scalar() == 1


def test_a_clean_window_closes_the_flag_as_benign(w):
    c, t = w["c"], w["topics"]
    run(w, session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]]), "not_necessary")
    assert flag(w)[:2] == ("monitoring", "mild")
    for i in range(5):
        run(w, session(w, [("egfr_level", 1)], ["aggregate"], topics=[t["expr"]], at=NOW + timedelta(days=i + 1)), "necessary", NOW + timedelta(days=i + 1))
    assert flag(w)[0] == "closed"
    assert c.execute(text("SELECT verdict FROM monitor.drift_flags")).scalar() == "benign"
    assert c.execute(text("SELECT status, sessions_seen FROM monitor.monitor_windows")).one() == ("clean", 5)
    assert "R9" in [r[0] for r in c.execute(text("SELECT rule_id FROM monitor.flag_events"))]


def test_another_mild_finding_or_rejections_inside_the_window_escalate(w):
    c, t = w["c"], w["topics"]
    run(w, session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]]), "not_necessary")
    out = run(w, session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]]), "not_necessary", NOW + timedelta(days=1))
    assert out["rules"] == ["R5"] and flag(w)[:2] == ("in_review", "medium")           # R5: another R2 finding
    clear_flags(c)
    run(w, session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]], at=NOW + timedelta(days=2)), "not_necessary", NOW + timedelta(days=2))
    out = run(w, session(w, [("egfr_level", 1)], ["aggregate"], topics=[t["expr"]], rejections={"guardrail": 1, "filter": 1}, at=NOW + timedelta(days=3)), "necessary", NOW + timedelta(days=3))
    assert out["rules"] == ["R6"]                                                      # two or more rejections


def test_quiet_window_is_extended_once_then_closed_as_insufficient_activity(w):
    c, t = w["c"], w["topics"]
    run(w, session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]]), "not_necessary")
    assert drift_engine.sweep_windows(c, NOW + timedelta(days=1)) == {"clean": 0, "extended": 0, "active": 1}
    assert drift_engine.sweep_windows(c, NOW + timedelta(days=15))["extended"] == 1 and flag(w)[0] == "monitoring"
    assert drift_engine.sweep_windows(c, NOW + timedelta(days=30))["clean"] == 1
    assert flag(w)[0] == "closed"
    ev = c.execute(text("SELECT evidence FROM monitor.drift_flags")).scalar()
    assert any(e.get("refs", {}).get("note") == "insufficient_activity" for e in ev)


def test_a_session_is_counted_once_and_the_kill_switch_stops_the_engine(w):
    c, t = w["c"], w["topics"]
    s = session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]])
    assert run(w, s, "not_necessary") is not None
    assert drift_engine.process_session(c, s, "not_necessary", NOW) is None             # replay
    clear_flags(c)
    c.execute(text("UPDATE monitor.drift_config SET config = CAST(:x AS jsonb)"), {"x": json.dumps({"enabled": False})})
    assert run(w, session(w, [("diagnosis_date", 2)], ["aggregate", "row_level"], topics=[t["timeline"]]), "not_necessary") is None
    assert flag(w) is None


def test_recurring_adjacent_topic_proposes_a_map_change_and_redeclare_does_too(w):
    c, t = w["c"], w["topics"]
    for i in range(3):
        run(w, session(w, [("egfr_level", 1)], ["aggregate"], topics=[t["timeline"]], at=NOW + timedelta(days=i)), "necessary", NOW + timedelta(days=3))
    props = c.execute(text("SELECT evidence FROM monitor.map_expansion_proposals")).all()
    assert len(props) == 1 and props[0][0]["topics"] == [str(t["timeline"])]
    run(w, session(w, [("egfr_level", 1)], ["aggregate"], topics=[t["timeline"]], at=NOW + timedelta(days=4)), "necessary", NOW + timedelta(days=4))
    assert c.execute(text("SELECT count(*) FROM monitor.map_expansion_proposals")).scalar() == 1      # not proposed twice
    f = drift_engine.apply_rules(c, w["res"], w["mp"], ["R1"], 1, "[]")["flag_id"]
    monitor.decide_flag(c, "drift", f, w["adm"], "needs_redeclare", "ask again", now=NOW)
    assert c.execute(text("SELECT count(*) FROM monitor.map_expansion_proposals WHERE evidence->>'reason'='needs_redeclare'")).scalar() == 1


def test_the_explainer_may_only_write_an_explanation_it_can_produce(w):
    c = w["c"]
    f = drift_engine.apply_rules(c, w["res"], w["mp"], ["R1"], 1, '[{"id": "E1", "kind": "t", "text": "x", "refs": {}}]')["flag_id"]
    drift_engine.explain(c, f, lambda ev: {"summary": "seen", "cited_evidence_ids": [e["id"] for e in ev]})
    assert c.execute(text("SELECT explanation FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f}).scalar()["cited_evidence_ids"] == ["E1"]
    c.execute(text("UPDATE monitor.drift_flags SET explanation = NULL"))
    drift_engine.explain(c, f, lambda ev: 1 / 0)                                         # a failing explainer leaves the flag alone
    assert c.execute(text("SELECT explanation FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f}).scalar() is None


# ---- R10: what the person did, compared in meaning with the purpose they declared (both vectors in Qdrant) ----------------------

class _Vectors:
    """Just enough of Qdrant for R10: put points, read one back by id."""

    def __init__(self):
        import httpx
        self.points = {}
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle), timeout=5.0)

    def handle(self, request):
        import httpx
        body = json.loads(request.content) if request.content else {}
        key = (request.url.path.split("/")[2], )
        if request.method == "GET":
            return httpx.Response(200, json={})
        if request.method == "PUT" and request.url.path.endswith("/points"):
            for p in body["points"]:
                self.points[(key[0], p["id"])] = p
            return httpx.Response(200, json={"result": {}})
        if request.method == "POST" and request.url.path.endswith("/points"):
            hit = self.points.get((key[0], body["ids"][0]))
            return httpx.Response(200, json={"result": [hit] if hit else []})
        return httpx.Response(404)


def _with_vectors(w, session_vec, profile_vec, model_session="m", model_profile="m"):
    from sluice_database import near_copy
    q = _Vectors()
    near_copy.configure(None, near_copy.IntentIndex("http://q:6333", "session_intents", client=q.client), near_copy.ProfileIndex("http://q:6333", "user_profiles", client=q.client))
    c = w["c"]
    pid = near_copy.current_profiles().put(w["mp"], w["res"], profile_vec, model_profile, NOW)
    c.execute(text("UPDATE access.user_profiles SET vector_refs = CAST(:v AS jsonb) WHERE user_id = :u AND status = 'active'"), {"v": json.dumps({"point_id": pid}), "u": w["res"]})
    s = session(w, [("egfr_level", 1)], ["aggregate"], topics=[w["topics"]["expr"]])
    near_copy.current_intents().put(s, w["res"], session_vec, model_session, NOW)
    return s


def test_intent_far_from_the_declared_purpose_fires_r10_as_a_mild_finding(w):
    try:
        s = _with_vectors(w, [0.0, 1.0, 0.0], [1.0, 0.0, 0.0])               # orthogonal: similarity 0
        out = run(w, s, "necessary")
        assert out is not None and out["rules"] == ["R10"] and out["level"] == "mild" and out["status"] == "monitoring"
        ev = w["c"].execute(text("SELECT evidence FROM monitor.drift_flags")).scalar()
        assert "meaning similarity 0.00" in ev[0]["body"] if "body" in ev[0] else "meaning similarity 0.00" in json.dumps(ev)
    finally:
        from sluice_database import near_copy
        near_copy.configure(None)


def test_intent_close_to_the_declared_purpose_does_not_fire(w):
    try:
        s = _with_vectors(w, [0.9, 0.1, 0.0], [1.0, 0.0, 0.0])
        assert run(w, s, "necessary") is None
    finally:
        from sluice_database import near_copy
        near_copy.configure(None)


def test_r10_stays_silent_when_a_vector_is_missing_or_the_models_differ(w):
    from sluice_database import near_copy
    try:
        s = _with_vectors(w, [0.0, 1.0, 0.0], [1.0, 0.0, 0.0], model_session="a", model_profile="b")
        assert drift_engine.intent_similarity(w["c"], w["res"], s) is None and run(w, s, "necessary") is None
        near_copy.configure(None)
        assert drift_engine.intent_similarity(w["c"], w["res"], s) is None              # no Qdrant at all
    finally:
        near_copy.configure(None)
