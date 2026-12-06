import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sluice_core.errors import SluiceError
from sluice_database import credentials, demo, sessions
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")
PW = "demo-password-123"


@pytest.fixture()
def eng():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return create_engine(URL)


def count(c, sql):
    return c.execute(text(sql)).scalar()


def test_reset_seeds_accounts_that_can_sign_in(eng):
    with eng.begin() as c:
        out = demo.reset_control(c, PW)
    with eng.connect() as c:
        assert count(c, "SELECT count(*) FROM identity.users") == 5 and count(c, "SELECT count(*) FROM identity.admins") == 2
        assert count(c, "SELECT count(*) FROM catalog.catalog_columns WHERE tier = 3") == 1
        uid, role = credentials.authenticate(c, "elena.marquez@lakeshore-university.example", PW)
        assert str(uid) == out["users"]["elena.marquez@lakeshore-university.example"] and role == "researcher"
        assert credentials.authenticate(c, "priya.raman@sluice.example", PW)[1] == "admin"
        with pytest.raises(SluiceError):
            credentials.authenticate(c, "elena.marquez@lakeshore-university.example", "wrong-password!!")
        assert float(c.execute(text("SELECT value FROM platform.platform_settings WHERE key='throttle_factor'")).scalar()) == 0.5


def test_reset_removes_activity_but_keeps_settings_and_codes(eng):
    with eng.begin() as c:
        demo.reset_control(c, PW)
        uid = c.execute(text("SELECT user_id FROM identity.users WHERE email='elena.marquez@lakeshore-university.example'")).scalar()
        sessions.touch_session(c, uid, "researcher")
        c.execute(text("UPDATE platform.platform_settings SET value='7'::jsonb WHERE key='k_small_cohort'"))
        c.execute(text("INSERT INTO platform.audit_log (actor_type, action, target_type, detail) VALUES ('system','x','y','{}')"))
    with eng.begin() as c:
        demo.reset_control(c, PW)
    with eng.connect() as c:
        assert count(c, "SELECT count(*) FROM chat.sessions") == 0 and count(c, "SELECT count(*) FROM platform.audit_log") == 0
        assert count(c, "SELECT count(*) FROM identity.users") == 5                              # re-seeded, not doubled
        assert count(c, "SELECT value::text FROM platform.platform_settings WHERE key='k_small_cohort'") == "7"   # an admin's change survives
        assert count(c, "SELECT count(*) FROM platform.guardrail_codes") >= 9


def test_an_admin_set_value_is_not_overwritten_by_the_demo_value(eng):
    with eng.begin() as c:
        c.execute(text("UPDATE platform.platform_settings SET value='250'::jsonb WHERE key='view_max_rows'"))
        demo.reset_control(c, PW)
    with eng.connect() as c:
        assert count(c, "SELECT value::text FROM platform.platform_settings WHERE key='view_max_rows'") == "250"


def test_the_script_refuses_outside_a_demo_environment(monkeypatch, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("demo_reset", Path(__file__).resolve().parents[3] / "scripts" / "demo_reset.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.delenv("SLUICE_ENV", raising=False)
    assert mod.main(["--yes"]) == 2
    monkeypatch.setenv("SLUICE_ENV", "production")
    assert mod.main(["--yes"]) == 2
    monkeypatch.setenv("SLUICE_ENV", "demo")
    assert mod.main([]) == 2                                                                    # needs --yes
    assert "refusing" in capsys.readouterr().err


def test_the_script_resets_a_database_end_to_end(eng, monkeypatch, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("demo_reset", Path(__file__).resolve().parents[3] / "scripts" / "demo_reset.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("SLUICE_ENV", "test")
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.delenv("SLUICE_DATA_DATABASE_URL", raising=False)
    assert mod.main(["--yes"]) == 0
    out = capsys.readouterr().out
    pw = out.split("password: ")[1].split()[0]
    with eng.connect() as c:
        assert credentials.authenticate(c, "mei.tanaka@harborview-institute.example", pw)[1] == "researcher"


def test_data_plane_reset_drops_view_schemas_and_recreates_the_synthetic_table():
    from sqlalchemy.engine import make_url
    data = create_engine(make_url(URL).set(database=os.environ.get("SLUICE_TEST_DATA_DB", "sluice_data")))
    with data.begin() as c:
        c.execute(text("CREATE SCHEMA IF NOT EXISTS u_deadbeef00000000"))
        c.execute(text("CREATE TABLE IF NOT EXISTS u_deadbeef00000000.t (x int)"))
        demo.reset_data(c)
    with data.connect() as c:
        assert count(c, "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'u\\_%'") == 0
        assert count(c, "SELECT count(*) FROM public.isolates") == 500
        assert count(c, "SELECT count(DISTINCT pathogen) FROM public.isolates") >= 8
        assert count(c, "SELECT count(*) FROM public.isolates WHERE host_type = 'human' AND patient_ref IS NULL") == 0     # only human isolates carry a patient id
