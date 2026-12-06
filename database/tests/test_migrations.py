"""Migration and role tests. They need a Postgres database that can be wiped.

Set SLUICE_TEST_DATABASE_URL, for example postgresql+psycopg://postgres@localhost:5432/sluice_test.
The tests run migrations down to base and back up, so never point this at a database you care about.
"""
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")

SQL_DIR = Path(__file__).resolve().parents[1] / "migrations"
SCHEMAS = ["identity", "access", "catalog", "workspace", "chat", "monitor", "platform"]
ROLES = ["app_rw", "detector_rw", "analyzer_ro", "admin_ro", "catalog_ro", "create_api"]


def alembic_config() -> Config:
    cfg = Config(str(SQL_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SQL_DIR))
    return cfg


@pytest.fixture(scope="module")
def engine():
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(URL)
    yield eng
    eng.dispose()


def scalar(engine, sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).scalar()


def can(engine, role, table, privilege):
    return scalar(engine, "SELECT has_table_privilege(:r, :t, :p)", r=role, t=table, p=privilege)


def test_all_schemas_and_head_revision(engine):
    found = {r[0] for r in engine.connect().execute(text(
        "SELECT nspname FROM pg_namespace WHERE nspname = ANY(:s)"), {"s": SCHEMAS})}
    assert found == set(SCHEMAS)
    assert scalar(engine, "SELECT version_num FROM alembic_version") == "0024"


def test_key_tables_exist(engine):
    expected = [
        "identity.users", "identity.admins", "identity.user_credentials", "access.access_requests", "access.decisions",
        "access.access_grants", "access.request_appeals", "catalog.catalog_tables",
        "workspace.views", "workspace.api_keys", "chat.sessions", "monitor.user_maps",
        "monitor.drift_flags", "monitor.collusion_flags", "platform.agent_runs",
        "platform.generated_sql", "platform.event_outbox", "platform.pipeline_runs",
        "platform.user_enforcements", "platform.audit_log", "platform.v_tickets",
    ]
    for name in expected:
        assert scalar(engine, "SELECT to_regclass(:n)", n=name) is not None, name


def test_downgrade_and_upgrade_again():
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    eng = create_engine(URL)
    with eng.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_namespace WHERE nspname = ANY(:s)"), {"s": SCHEMAS}).scalar() == 0
        assert c.execute(text("SELECT count(*) FROM pg_roles WHERE rolname = ANY(:r)"), {"r": ROLES}).scalar() == 0
    command.upgrade(cfg, "head")
    eng.dispose()


def test_settings_seeded_and_open_values_are_null(engine):
    rows = dict(engine.connect().execute(text("SELECT key, value FROM platform.platform_settings")).all())
    assert "visitor_question_limit" not in rows   # dropped in 0023
    assert rows["k_small_cohort"] == 10
    assert rows["query_timeout_seconds"] == 30
    assert rows["sample_rows_cap"] == 10
    assert rows["view_max_rows"] is None
    assert rows["throttle_factor"] is None


# --- role privileges -------------------------------------------------------------------------

def test_catalog_ro_reads_catalog_only(engine):
    assert can(engine, "catalog_ro", "catalog.catalog_tables", "SELECT")
    assert not can(engine, "catalog_ro", "catalog.catalog_tables", "INSERT")
    for t in ["identity.users", "access.access_requests", "chat.chat_messages", "workspace.views"]:
        assert not can(engine, "catalog_ro", t, "SELECT"), t


def test_analyzer_ro_sees_only_tickets_view(engine):
    assert can(engine, "analyzer_ro", "platform.v_tickets", "SELECT")
    assert not can(engine, "analyzer_ro", "platform.v_tickets", "INSERT")
    for t in ["access.access_requests", "identity.users", "monitor.drift_flags", "platform.audit_log"]:
        assert not can(engine, "analyzer_ro", t, "SELECT"), t


def test_admin_ro_reads_everything_writes_nothing(engine):
    for t in ["identity.users", "access.decisions", "monitor.drift_flags", "platform.audit_log"]:
        assert can(engine, "admin_ro", t, "SELECT"), t
        for p in ["INSERT", "UPDATE", "DELETE"]:
            assert not can(engine, "admin_ro", t, p), (t, p)


def test_detector_rw_cannot_touch_grants_or_decisions(engine):
    assert can(engine, "detector_rw", "monitor.drift_flags", "UPDATE")
    assert can(engine, "detector_rw", "monitor.session_facts", "INSERT")
    for t in ["access.access_grants", "access.decisions", "access.user_profiles", "platform.user_enforcements"]:
        assert can(engine, "detector_rw", t, "SELECT"), t
        for p in ["INSERT", "UPDATE", "DELETE"]:
            assert not can(engine, "detector_rw", t, p), (t, p)


def test_app_rw_writes_outside_monitor_only(engine):
    assert can(engine, "app_rw", "access.access_grants", "INSERT")
    assert can(engine, "app_rw", "platform.audit_log", "INSERT")
    assert not can(engine, "app_rw", "platform.audit_log", "UPDATE")
    assert not can(engine, "app_rw", "platform.audit_log", "DELETE")
    assert not can(engine, "app_rw", "platform.assistant_queries", "UPDATE")
    assert not can(engine, "app_rw", "monitor.session_facts", "INSERT")
    assert not can(engine, "app_rw", "monitor.signatures", "UPDATE")


def test_create_api_has_no_control_plane_access(engine):
    rows = engine.connect().execute(text(
        "SELECT table_schema || '.' || table_name FROM information_schema.tables "
        "WHERE table_schema = ANY(:s)"), {"s": SCHEMAS}).all()
    assert rows
    for (t,) in rows:
        for p in ["SELECT", "INSERT", "UPDATE", "DELETE"]:
            assert not can(engine, "create_api", t, p), (t, p)


# --- database invariants ---------------------------------------------------------------------

def _seed_decline(conn):
    """Insert one researcher, two admins, a request and an admin-1 decline. Returns ids."""
    ids = {}
    for key, role, email in [("res", "researcher", "r@example.org"), ("a1", "admin", "a1@example.org"),
                             ("a2", "admin", "a2@example.org")]:
        ids[key] = conn.execute(text(
            "INSERT INTO identity.users (platform_role, email, full_name) VALUES (:r, :e, :n) RETURNING user_id"),
            {"r": role, "e": email, "n": key}).scalar()
    for key in ("a1", "a2"):
        conn.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:i, 'reviewer')"),
                     {"i": ids[key]})
    ids["req"] = conn.execute(text(
        "INSERT INTO access.access_requests (user_id, status, form_version, consent_version, consented_at, "
        "submitted_at, sla_due_at, expires_at, access_duration_months) "
        "VALUES (:u, 'declined', 'f1', 'c1', now(), now(), now(), now() + interval '30 days', 3) RETURNING request_id"),
        {"u": ids["res"]}).scalar()
    ids["dec"] = conn.execute(text(
        "INSERT INTO access.decisions (subject_type, subject_id, admin_id, outcome, reason_code) "
        "VALUES ('access_request', :s, :a, 'declined', 'x') RETURNING decision_id"),
        {"s": ids["req"], "a": ids["a1"]}).scalar()
    return ids


def test_appeal_reviewer_must_differ_from_original_decider(engine):
    with engine.connect() as conn:
        trans = conn.begin()
        ids = _seed_decline(conn)
        insert = ("INSERT INTO access.request_appeals (request_id, decision_id, appeal_text, reviewer_id, expires_at) "
                  "VALUES (:r, :d, 't', :rev, now() + interval '30 days')")
        conn.execute(text("SAVEPOINT s"))
        with pytest.raises(DBAPIError, match="appeal reviewer must differ"):
            conn.execute(text(insert), {"r": ids["req"], "d": ids["dec"], "rev": ids["a1"]})
        conn.execute(text("ROLLBACK TO SAVEPOINT s"))
        conn.execute(text(insert), {"r": ids["req"], "d": ids["dec"], "rev": ids["a2"]})
        trans.rollback()


def test_only_one_live_grant_per_user_and_table(engine):
    with engine.connect() as conn:
        trans = conn.begin()
        ids = _seed_decline(conn)
        db = conn.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('d','d') RETURNING database_id")).scalar()
        tb = conn.execute(text("INSERT INTO catalog.catalog_tables (database_id, name, description) VALUES (:d,'t','t') RETURNING table_id"), {"d": db}).scalar()
        grant = ("INSERT INTO access.access_grants (user_id, table_id, request_id, decision_id, starts_at, expires_at) "
                 "VALUES (:u, :t, :r, :d, now(), now() + interval '30 days')")
        params = {"u": ids["res"], "t": tb, "r": ids["req"], "d": ids["dec"]}
        conn.execute(text(grant), params)
        conn.execute(text("SAVEPOINT s"))
        with pytest.raises(DBAPIError, match="one_live_grant"):
            conn.execute(text(grant), params)
        trans.rollback()


def test_enforcement_needs_a_decision(engine):
    with engine.connect() as conn:
        trans = conn.begin()
        ids = _seed_decline(conn)
        with pytest.raises(DBAPIError, match="decision_id"):
            conn.execute(text(
                "INSERT INTO platform.user_enforcements (user_id, action, requested_by) VALUES (:u, 'throttle', :a)"),
                {"u": ids["res"], "a": ids["a1"]})
        trans.rollback()
