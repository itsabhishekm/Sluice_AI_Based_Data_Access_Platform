import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sluice_core.errors import SluiceError
from sluice_database import access, drift_engine, monitor
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


@pytest.fixture()
def world():
    from pathlib import Path
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(URL)
    with eng.connect() as c:
        t = c.begin()

        def user(role, email):
            return c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES (:r,:e,:n) RETURNING user_id"),
                             {"r": role, "e": email, "n": email.split("@")[0]}).scalar()
        res, a1, a2 = user("researcher", "r@x.org"), user("admin", "a1@x.org"), user("admin", "a2@x.org")
        for a in (a1, a2):
            c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a,'reviewer')"), {"a": a})
        db = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
        tb = c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'samples','x') RETURNING table_id"), {"d": db}).scalar()
        rid = access.submit_request(c, res, [tb], 3, "c", "f", now=NOW)
        access.decide(c, rid, a1, "approved", "ok", now=NOW)
        did0 = c.execute(text("SELECT decision_id FROM access.decisions WHERE subject_id=:r"), {"r": rid}).scalar()
        prof = c.execute(text("INSERT INTO access.user_profiles (user_id, version, status, source_request_id, decision_id, interest_tags, "
                              "intent_summary, intent_tags, goal_type, knowledge_topics, knowledge_indirect, embedding_model, vector_refs) "
                              "VALUES (:u,1,'active',:r,:d,'{}','s','{}','publication','{}',false,'m','{}') RETURNING profile_id"),
                         {"u": res, "r": rid, "d": did0}).scalar()
        mp = c.execute(text("INSERT INTO monitor.user_maps (user_id, profile_id, version, status, declaration) VALUES (:u,:p,1,'live','{}') RETURNING map_id"),
                       {"u": res, "p": prof}).scalar()
        c.execute(text("INSERT INTO monitor.drift_config (version, status, config) VALUES (1,'live','{}')"))
        sess = c.execute(text("INSERT INTO chat.sessions (user_id, channel, role) VALUES (:u,'chat','researcher') RETURNING session_id"), {"u": res}).scalar()
        yield dict(c=c, res=res, a1=a1, a2=a2, mp=mp, sess=sess)
        t.rollback()


def open_flag(c, uid, mp, sess, rules, now=NOW):
    out = drift_engine.apply_rules(c, uid, mp, rules, 1, '[{"kind": "test", "text": "t", "refs": {}}]', sess, None, now)
    return out["flag_id"] if out else None


def test_one_open_flag_per_user_and_the_state_machine_widens_it(world):
    w = world
    c, args = w["c"], (w["res"], w["mp"], w["sess"])
    assert open_flag(c, *args, ["R4"]) is None                       # R4 means nothing without a window
    f1 = open_flag(c, *args, ["R2"])
    assert c.execute(text("SELECT status, level FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f1}).one() == ("monitoring", "mild")
    assert c.execute(text("SELECT status, sessions_target FROM monitor.monitor_windows WHERE flag_id=:f"), {"f": f1}).one() == ("active", 5)
    f2 = open_flag(c, *args, ["R4"])
    assert f1 == f2 and c.execute(text("SELECT status, level FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f1}).one() == ("in_review", "medium")
    assert c.execute(text("SELECT status FROM monitor.monitor_windows WHERE flag_id=:f"), {"f": f1}).scalar() == "escalated"
    open_flag(c, *args, ["R1"])
    rules, level = c.execute(text("SELECT rule_ids, level FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f1}).one()
    assert rules == ["R1", "R2", "R4", "R8"] and level == "high"
    assert [r[0] for r in c.execute(text("SELECT rule_id FROM monitor.flag_events WHERE flag_id=:f ORDER BY event_id"), {"f": f1})] == ["R2", "R4", "R1", "R8"]
    ids = [e["id"] for e in c.execute(text("SELECT evidence FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f1}).scalar()]
    assert ids == ["E1", "E2", "E3"]                                 # every evidence item has an id the explainer can cite


def test_decide_flag_closes_it_and_records_decision(world):
    w = world
    f = open_flag(w["c"], w["res"], w["mp"], w["sess"], ["R1"])
    with pytest.raises(SluiceError) as e:
        monitor.decide_flag(w["c"], "drift", f, w["a1"], "maybe", "x")
    assert e.value.code == "decision_required"
    did = monitor.decide_flag(w["c"], "drift", f, w["a1"], "confirmed_drift", "off topic", now=NOW)
    assert w["c"].execute(text("SELECT status, verdict, decision_id FROM monitor.drift_flags WHERE flag_id=:f"), {"f": f}).one() == ("closed", "confirmed_drift", did)
    with pytest.raises(SluiceError):
        monitor.decide_flag(w["c"], "drift", f, w["a1"], "benign", "x")


def test_enforcement_needs_second_admin_then_applies_idempotently_then_lifts(world):
    w = world
    c = w["c"]
    f = open_flag(c, w["res"], w["mp"], w["sess"], ["R1"])
    did = monitor.decide_flag(c, "drift", f, w["a1"], "confirmed_drift", "x", now=NOW)
    eid = monitor.request_enforcement(c, w["res"], "suspend", did, w["a1"], "off topic")
    with pytest.raises(SluiceError) as e:
        monitor.approve_enforcement(c, eid, w["a1"])
    assert e.value.code == "same_admin"
    assert monitor.applied_actions(c, w["res"]) == set()
    assert monitor.mark_applied(c, eid, "ref-1") is False          # pending rows cannot be applied
    monitor.approve_enforcement(c, eid, w["a2"])
    assert c.execute(text("SELECT count(*) FROM platform.event_outbox WHERE topic='enforcement.requested'")).scalar() == 1
    assert monitor.mark_applied(c, eid, "ref-1") is True
    assert monitor.mark_applied(c, eid, "ref-1") is False          # callback replay changes nothing
    assert monitor.applied_actions(c, w["res"]) == {"suspend"}
    monitor.lift_enforcement(c, eid, w["a2"])
    assert monitor.applied_actions(c, w["res"]) == set()
    with pytest.raises(SluiceError):
        monitor.lift_enforcement(c, eid, w["a2"])


def test_rejected_enforcement_never_applies(world):
    w = world
    c = w["c"]
    f = open_flag(c, w["res"], w["mp"], w["sess"], ["R1"])
    did = monitor.decide_flag(c, "drift", f, w["a1"], "false_positive", "x", now=NOW)
    eid = monitor.request_enforcement(c, w["res"], "throttle", did, w["a1"])
    monitor.approve_enforcement(c, eid, w["a2"], approve=False)
    assert monitor.mark_applied(c, eid, "ref-9") is False
    assert uuid4() != eid


def test_a_fresh_database_gets_a_live_rule_set_on_first_use():
    """No migration seeds drift_config or collusion_config, and flags point at a config version by foreign key.
    Without a live row the engines used version 0, which no row has, so the first flag on a new deployment failed."""
    from pathlib import Path

    from sluice_database import collusion
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    with create_engine(URL).begin() as c:
        assert c.execute(text("SELECT count(*) FROM monitor.drift_config")).scalar() == 0
        for mod, table in ((drift_engine, "drift_config"), (collusion, "collusion_config")):
            v, conf = mod.live_config(c)
            assert v == 1 and conf.get("enabled", True) is True
            assert mod.live_config(c)[0] == 1
            assert c.execute(text(f"SELECT count(*) FROM monitor.{table} WHERE status = 'live'")).scalar() == 1
