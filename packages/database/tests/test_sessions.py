import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sluice_database import access, sessions
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


@pytest.fixture()
def conn():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    with create_engine(URL).connect() as c:
        t = c.begin()
        yield c
        t.rollback()


def user(c):
    return c.execute(text("INSERT INTO identity.users (platform_role, email, full_name) VALUES ('researcher','r@x.org','r') RETURNING user_id")).scalar()


def test_session_is_reused_while_active_then_closed_once_when_idle(conn):
    u = user(conn)
    s1 = sessions.touch_session(conn, u, "researcher", NOW)
    assert sessions.touch_session(conn, u, "researcher", NOW + timedelta(minutes=10)) == s1
    assert sessions.close_idle_sessions(conn, NOW + timedelta(minutes=20)) == 0
    assert sessions.close_idle_sessions(conn, NOW + timedelta(minutes=50)) == 1
    assert sessions.close_idle_sessions(conn, NOW + timedelta(minutes=60)) == 0          # not closed twice
    assert conn.execute(text("SELECT count(*) FROM platform.event_outbox WHERE topic='session.closed'")).scalar() == 1
    assert sessions.touch_session(conn, u, "researcher", NOW + timedelta(minutes=70)) != s1   # a new one starts


def test_stale_requests_expire(conn):
    u = user(conn)
    db = conn.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
    tb = conn.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'t','x') RETURNING table_id"), {"d": db}).scalar()
    rid = access.submit_request(conn, u, [tb], 3, "c", "f", now=NOW)
    assert sessions.expire_stale_requests(conn, NOW + timedelta(days=5)) == 0
    assert sessions.expire_stale_requests(conn, NOW + timedelta(days=31)) == 1
    assert conn.execute(text("SELECT status FROM access.access_requests WHERE request_id=:r"), {"r": rid}).scalar() == "expired"
