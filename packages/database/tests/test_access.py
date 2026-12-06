import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sluice_core.errors import SluiceError
from sluice_database import access
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


@pytest.fixture()
def conn():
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
        yield c
        t.rollback()


def seed(c):
    def user(role, email):
        return c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES (:r, :e, :n) RETURNING user_id"), {"r": role, "e": email, "n": email.split('@')[0]}).scalar()
    res, adm = user("researcher", "r@x.org"), user("admin", "a@x.org")
    c.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a, 'reviewer')"), {"a": adm})
    db = c.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
    tabs = [c.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,:n,'x') RETURNING table_id"), {"d": db, "n": n}).scalar() for n in ("samples", "labs", "extra")]
    return res, adm, tabs


def submit(c, res, tabs, **kw):
    return access.submit_request(c, res, tabs, 3, "c1", "f1", now=NOW, **kw)


def test_submit_creates_request_event_and_audit(conn):
    res, adm, tabs = seed(conn)
    rid = submit(conn, res, tabs[:2])
    assert conn.execute(text("SELECT status FROM access.access_requests WHERE request_id=:r"), {"r": rid}).scalar() == "submitted"
    assert conn.execute(text("SELECT count(*) FROM platform.event_outbox WHERE topic='request.submitted' AND key=:k"), {"k": f"submit:{rid}"}).scalar() == 1
    assert conn.execute(text("SELECT count(*) FROM platform.audit_log WHERE action='request.submitted'")).scalar() == 1


def test_second_open_request_and_bad_input_rejected(conn):
    res, adm, tabs = seed(conn)
    submit(conn, res, tabs[:1])
    for kw, code in [({}, "request_open")]:
        with pytest.raises(SluiceError) as e:
            submit(conn, res, tabs[:1], **kw)
        assert e.value.code == code
    with pytest.raises(SluiceError) as e:
        access.submit_request(conn, res, [], 3, "c", "f", now=NOW)
    assert e.value.code in ("step_incomplete", "request_open")


def test_approve_creates_grants_with_expiry_and_event(conn):
    res, adm, tabs = seed(conn)
    rid = submit(conn, res, tabs[:2])
    access.decide(conn, rid, adm, "approved", "ok", now=NOW)
    g = access.active_grants(conn, res, NOW + timedelta(days=1))
    assert set(g.values()) == {"samples", "labs"}
    assert access.active_grants(conn, res, NOW + timedelta(days=95)) == {}
    assert conn.execute(text("SELECT count(*) FROM platform.event_outbox WHERE topic='access.approved'")).scalar() == 1


def test_reduced_approval_grants_only_chosen_tables(conn):
    res, adm, tabs = seed(conn)
    rid = submit(conn, res, tabs[:2])
    access.decide(conn, rid, adm, "approved_reduced", "partial", table_ids=[tabs[0]], now=NOW)
    assert list(access.active_grants(conn, res, NOW).values()) == ["samples"]


def test_widening_needs_note_and_wrong_use_of_reduced(conn):
    res, adm, tabs = seed(conn)
    rid = submit(conn, res, tabs[:1])
    with pytest.raises(SluiceError) as e:
        access.decide(conn, rid, adm, "approved", "ok", table_ids=[tabs[0], tabs[2]], now=NOW)
    assert e.value.code == "widening_needs_note"
    with pytest.raises(SluiceError) as e:
        access.decide(conn, rid, adm, "approved_reduced", "ok", now=NOW)
    assert e.value.code == "decision_required"
    access.decide(conn, rid, adm, "approved", "ok", table_ids=[tabs[0], tabs[2]], reason_note="supervisor asked", now=NOW)
    assert len(access.active_grants(conn, res, NOW)) == 2


def test_decline_grants_nothing_and_cannot_be_decided_twice(conn):
    res, adm, tabs = seed(conn)
    rid = submit(conn, res, tabs[:1])
    access.decide(conn, rid, adm, "declined", "unverified", now=NOW)
    assert access.active_grants(conn, res, NOW) == {}
    with pytest.raises(SluiceError):
        access.decide(conn, rid, adm, "approved", "ok", now=NOW)
    submit(conn, res, tabs[:1])   # a declined applicant may submit again


def test_missing_reason_rejected(conn):
    res, adm, tabs = seed(conn)
    rid = submit(conn, res, tabs[:1])
    with pytest.raises(SluiceError) as e:
        access.decide(conn, rid, adm, "approved", "", now=NOW)
    assert e.value.code == "decision_required"


def test_new_approval_supersedes_the_old_grant(conn):
    res, adm, tabs = seed(conn)
    r1 = submit(conn, res, tabs[:1])
    access.decide(conn, r1, adm, "approved", "ok", now=NOW)
    r2 = submit(conn, res, tabs[:1])
    access.decide(conn, r2, adm, "approved", "renewal", now=NOW + timedelta(days=10))
    live = conn.execute(text("SELECT count(*) FROM access.access_grants WHERE user_id=:u AND revoked_at IS NULL"), {"u": res}).scalar()
    assert live == 1


PROFILE = dict(interest_tags=["influenza"], intent_summary="study H3N2 drift", intent_tags=["surveillance"], goal_type="publication",
               knowledge_topics=["virology"], knowledge_indirect=False, embedding_model="stub", vector_refs={}, risk_index=22.5,
               risk_band="low", confidence="high", component_scores={"consistency": 0.9})


def test_profile_written_on_approval_only_and_versioned(conn):
    res, adm, tabs = seed(conn)
    r1 = submit(conn, res, tabs[:1])
    access.decide(conn, r1, adm, "declined", "no", now=NOW, profile=PROFILE)   # ignored: not an approval
    assert conn.execute(text("SELECT count(*) FROM access.user_profiles WHERE user_id=:u"), {"u": res}).scalar() == 0
    r2 = submit(conn, res, tabs[:1])
    access.decide(conn, r2, adm, "approved", "ok", now=NOW, profile=PROFILE)
    r3 = submit(conn, res, tabs[:1])
    access.decide(conn, r3, adm, "approved", "renew", now=NOW, profile=PROFILE)
    rows = conn.execute(text("SELECT version, status FROM access.user_profiles WHERE user_id=:u ORDER BY version"), {"u": res}).all()
    assert rows == [(1, "superseded"), (2, "active")]


def test_incomplete_profile_rejected(conn):
    res, adm, tabs = seed(conn)
    r = submit(conn, res, tabs[:1])
    with pytest.raises(SluiceError) as e:
        access.decide(conn, r, adm, "approved", "ok", now=NOW, profile={"goal_type": "x"})
    assert e.value.code == "bad_request"
