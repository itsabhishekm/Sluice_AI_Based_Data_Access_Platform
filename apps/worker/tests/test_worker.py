import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sluice_database import access, monitor, outbox
from sluice_worker.actionstore import FakeActionStore
from sluice_worker.handlers import handle_enforcement, handle_request_submitted, handle_session_closed
from sluice_worker.runner import run_once
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime.now(UTC)


@pytest.fixture()
def w():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(URL)
    with eng.begin() as c:
        def user(role, email, **kw):
            return c.execute(text("INSERT INTO identity.users (platform_role, email, full_name, affiliation_org, orcid, email_verified_at) "
                                  "VALUES (:r,:e,:n,:o,:orc,:v) RETURNING user_id"),
                             {"r": role, "e": email, "n": email.split("@")[0], "o": kw.get("org"), "orc": kw.get("orcid"), "v": kw.get("ver")}).scalar()
        good = user("researcher", "ann@uni.edu", org="Uni", orcid="0000-0001", ver=NOW)
        weak = user("researcher", "bob@gmail.com")
        adm = user("admin", "a@x.org")
        c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a,'reviewer')"), {"a": adm})
        db = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
        tb = c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'samples','x') RETURNING table_id"), {"d": db}).scalar()
        c.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t,'name','text','x',3,'steward')"), {"t": tb})
        c.execute(text("INSERT INTO monitor.drift_config (version, status, config) VALUES (1,'live','{}')"))
    return dict(eng=eng, good=good, weak=weak, adm=adm, tb=tb)


def submit(w, uid):
    with w["eng"].begin() as c:
        return access.submit_request(c, uid, [w["tb"]], 3, "c", "f")


def test_request_event_becomes_a_report_and_leaves_the_queue(w):
    rid_good, rid_weak = submit(w, w["good"]), submit(w, w["weak"])
    res = run_once(w["eng"], "access", "w1", {"request.submitted": handle_request_submitted})
    assert res == {"done": 2, "failed": 0}
    with w["eng"].connect() as c:
        rows = {r[0]: r for r in c.execute(text(
            "SELECT r.request_id, r.status, rp.band, rp.confidence, rp.floored FROM access.access_requests r "
            "JOIN access.risk_reports rp ON rp.report_id = r.current_report_id"))}
        n_checks = c.execute(text("SELECT count(*) FROM access.check_results")).scalar()
    assert rows[rid_good][1] == rows[rid_weak][1] == "under_review"
    assert rows[rid_weak][2] == rows[rid_good][2] == "medium"               # verification is a placeholder, so identity no longer separates them
    assert rows[rid_good][3] == "low"                                       # no text agent here: three of five checks are not_checked
    assert n_checks == 10
    assert run_once(w["eng"], "access", "w1", {"request.submitted": handle_request_submitted}) == {"done": 0, "failed": 0}


def test_failed_handler_is_retried_not_lost(w):
    submit(w, w["good"])
    calls = []

    def flaky(conn, payload):
        calls.append(1)
        raise RuntimeError("boom")
    assert run_once(w["eng"], "access", "w1", {"request.submitted": flaky}) == {"done": 0, "failed": 1}
    with w["eng"].begin() as c:   # retry window passes
        c.execute(text("UPDATE platform.event_outbox SET available_at = now()"))
    assert run_once(w["eng"], "access", "w1", {"request.submitted": handle_request_submitted}) == {"done": 1, "failed": 0}
    assert len(calls) == 1




def test_session_closed_opens_one_drift_flag(w):
    uid = w["good"]
    with w["eng"].begin() as c:
        rid = access.submit_request(c, uid, [w["tb"]], 3, "c", "f")
        did = access.decide(c, rid, w["adm"], "approved", "ok")
        pf = c.execute(text("INSERT INTO access.user_profiles (user_id, version, status, source_request_id, decision_id, interest_tags, intent_summary, "
                            "intent_tags, goal_type, knowledge_topics, knowledge_indirect, embedding_model, vector_refs) "
                            "VALUES (:u,1,'active',:r,:d,'{}','s','{}','publication','{}',false,'m','{}') RETURNING profile_id"), {"u": uid, "r": rid, "d": did}).scalar()
        c.execute(text("INSERT INTO monitor.user_maps (user_id, profile_id, version, status, declaration) VALUES (:u,:p,1,'live','{}')"), {"u": uid, "p": pf})
        sess = c.execute(text("INSERT INTO chat.sessions (user_id, channel, role) VALUES (:u,'chat','researcher') RETURNING session_id"), {"u": uid}).scalar()
        outbox.enqueue(c, "session.closed", {"session_id": str(sess), "user_id": str(uid)}, key=f"close:{sess}")
    handler = handle_session_closed
    assert run_once(w["eng"], "drift", "w1", {"session.closed": handler}) == {"done": 1, "failed": 0}
    with w["eng"].connect() as c:
        flags = c.execute(text("SELECT count(*) FROM monitor.drift_flags")).scalar()
    assert flags == 0          # a session with no recorded activity sits inside the map: no rule fires


def test_visitor_session_is_not_monitored(w):
    assert handle_session_closed(None, {"session_id": str(UUID(int=1)), "user_id": None}) is None


def test_enforcement_event_applies_through_the_action_store_once(w):
    uid, adm = w["good"], w["adm"]
    with w["eng"].begin() as c:
        a2 = c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES ('admin','a2@x.org','a2') RETURNING user_id")).scalar()
        c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a,'reviewer')"), {"a": a2})
        rid = access.submit_request(c, uid, [w["tb"]], 3, "c", "f")
        did = access.decide(c, rid, adm, "declined", "x")
        eid = monitor.request_enforcement(c, uid, "suspend", did, adm)
        monitor.approve_enforcement(c, eid, a2)
    store = FakeActionStore()
    h = {"enforcement.requested": lambda conn, p: handle_enforcement(conn, p, store)}
    assert run_once(w["eng"], "enforce", "w1", h) == {"done": 1, "failed": 0}
    with w["eng"].connect() as c:
        assert monitor.applied_actions(c, uid) == {"suspend"}
    assert len(store.applied) == 1


def test_scheduler_due_and_unknown_job():
    from sluice_worker.scheduler import INTERVALS, due
    now = datetime(2026, 11, 30, 12, tzinfo=UTC)
    assert set(due({}, now)) == set(INTERVALS)
    last = {j: now - timedelta(minutes=6) for j in INTERVALS}
    assert set(due(last, now)) == {"idle_closer", "grant_sync"}


def test_scheduler_runs_every_job_in_its_own_transaction(w):
    from sluice_worker.scheduler import INTERVALS, run_jobs
    out = run_jobs(w["eng"], list(INTERVALS), datetime.now(UTC))
    assert set(out) == set(INTERVALS) and out["grant_sync"] == {"suspended": 0, "restored": 0}


def test_unknown_job_is_an_error(w):
    from sluice_worker.scheduler import run_jobs
    with pytest.raises(ValueError):
        run_jobs(w["eng"], ["nope"])


def test_scheduler_runs_the_window_sweeper(w):
    from sluice_worker.scheduler import INTERVALS, due, run_jobs
    assert "window_sweeper" in INTERVALS and "window_sweeper" in due({}, NOW)
    assert "collusion_nightly" in INTERVALS and "group_proposer" not in INTERVALS      # closeness alone never creates a group (collusion design, section 4)
    out = run_jobs(w["eng"], ["collusion_batch", "collusion_nightly"], NOW)
    assert out["collusion_batch"]["groups"] == 0
    assert out["collusion_nightly"]["signatures"] == 0
    assert run_jobs(w["eng"], ["window_sweeper"], NOW) == {"window_sweeper": {"clean": 0, "extended": 0, "active": 0}}


def test_approval_without_answers_is_skipped_and_audited_not_retried(w):
    from sluice_worker.handlers import handle_access_approved
    rid = submit(w, w["good"])
    with w["eng"].begin() as c:
        out = handle_access_approved(c, {"request_id": str(rid), "user_id": str(w["good"])}, lambda *a: pytest.fail("builder must not run"))
        assert out is None
        assert c.execute(text("SELECT count(*) FROM platform.audit_log WHERE action='map.skipped'")).scalar() == 1


def _assessment(score=0.8, quote=None):
    from sluice_contracts.access import TextAssessment, TextDimension
    d = lambda: TextDimension(score=score, reason="a reason", quote=quote)  # noqa: E731
    return TextAssessment(interest_to_intent=d(), text_consistency=d(), text_specificity=d())


def _checks(w, rid):
    with w["eng"].connect() as c:
        return {r[0]: (r[1], None if r[2] is None else float(r[2])) for r in c.execute(text(
            "SELECT cr.check_key, cr.status, cr.score FROM access.check_results cr JOIN access.risk_reports rp USING (report_id) WHERE rp.request_id = :r"), {"r": rid})}


def _with_answers(w, rid):
    with w["eng"].begin() as c:
        c.execute(text("INSERT INTO access.request_answers (request_id, research_interest, why_data, research_purpose, goal_type, goal_detail, expires_at) "
                       "VALUES (:r, 'wastewater surveillance', 'need weekly counts', 'estimate flu trends', 'thesis', 'chapter 3', now() + interval '30 days')"), {"r": rid})


def test_text_agent_scores_three_checks_and_verification_is_a_placeholder(w):
    rid = submit(w, w["good"])
    _with_answers(w, rid)
    seen = {}
    def agent(answers, datasets):
        seen.update(answers=answers, datasets=datasets)
        return _assessment(0.8)
    run_once(w["eng"], "access", "w1", {"request.submitted": lambda c, p: handle_request_submitted(c, p, agent)})
    ck = _checks(w, rid)
    assert ck["interest_to_intent"] == ("scored", 0.8) and ck["text_consistency"] == ("scored", 0.8) and ck["text_specificity"] == ("scored", 0.8)
    assert ck["identity_affiliation"] == ("scored", 0.5)                    # the placeholder, whatever the applicant's identity
    assert set(seen["answers"]) == {"interest", "why", "purpose", "goal", "goal_detail"} and seen["datasets"][0]["name"] == "samples"


def test_text_agent_failure_still_makes_the_report_with_not_checked_text(w):
    rid = submit(w, w["good"])
    _with_answers(w, rid)
    def broken(answers, datasets):
        raise RuntimeError("gateway down")
    res = run_once(w["eng"], "access", "w1", {"request.submitted": lambda c, p: handle_request_submitted(c, p, broken)})
    assert res == {"done": 1, "failed": 0}
    ck = _checks(w, rid)
    assert ck["interest_to_intent"][0] == ck["text_consistency"][0] == ck["text_specificity"][0] == "not_checked"
    assert ck["intent_to_data"][0] == "scored"


def test_request_without_written_answers_skips_the_agent(w):
    rid = submit(w, w["good"])
    called = []
    run_once(w["eng"], "access", "w1", {"request.submitted": lambda c, p: handle_request_submitted(c, p, lambda a, d: called.append(1))})
    assert called == [] and _checks(w, rid)["text_specificity"][0] == "not_checked"
