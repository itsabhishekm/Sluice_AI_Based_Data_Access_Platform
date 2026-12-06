import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sluice_database import demo, demo_mock
from sluice_database.demo_data import CATALOG
from sluice_worker import handlers
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")


def test_mock_data_fills_every_screen():
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    control = create_engine(URL)
    data = create_engine(make_url(URL).set(database=os.environ.get("SLUICE_TEST_DATA_DB", "sluice_data")))
    with control.begin() as c:
        out = demo_mock.seed_mock(c, data, "demo-password-123", handlers)
    try:
        _check(control, data, out)
    finally:   # a view-change flag has no opening session, which the next test's downgrade cannot undo, so leave the database empty
        with control.begin() as c:
            demo.wipe(c)


def _check(control, data, out):
    one = lambda c, q: c.execute(text(q)).scalar()  # noqa: E731
    with control.connect() as c:
        assert one(c, "SELECT count(*) FROM identity.users WHERE platform_role = 'researcher'") >= 6
        assert one(c, "SELECT count(DISTINCT user_id) FROM workspace.views WHERE status = 'ready'") >= 6
        assert one(c, "SELECT count(*) FROM workspace.views WHERE status <> 'ready'") == 0
        assert one(c, "SELECT count(*) FROM monitor.drift_flags WHERE status <> 'closed'") >= 2
        assert one(c, "SELECT count(*) FROM monitor.collusion_flags WHERE status <> 'closed'") == 1
        assert {r[0] for r in c.execute(text("SELECT status FROM access.access_requests"))} >= {"approved", "under_review", "more_info_needed", "declined"}
        assert one(c, "SELECT count(*) FROM access.request_appeals") == 1
        assert one(c, "SELECT count(*) FROM platform.event_outbox WHERE done_at IS NULL") == 0
        assert one(c, "SELECT count(*) FROM monitor.user_maps WHERE status = 'live'") == 7
        assert one(c, "SELECT count(*) FROM platform.v_tickets WHERE user_name IS NULL") == 0       # the admin assistant can say who a ticket is about
        assert one(c, "SELECT count(*) FROM platform.v_tickets WHERE ticket_type = 'drift' AND coalesce(reason, '') <> ''") >= 1   # and why a flag was raised
        assert one(c, "SELECT count(*) FROM platform.v_tickets WHERE ticket_type = 'access' AND outcome = 'approved'") >= 1   # and how many requests were approved
        assert one(c, "SELECT count(*) FROM platform.v_tickets WHERE ticket_type = 'access' AND coalesce(reason, '') = ''") == 0     # every access request explains itself
        assert one(c, "SELECT count(*) FROM platform.v_tickets t JOIN access.access_requests r ON r.request_id = t.ref_id "
                      "JOIN access.risk_reports rr ON rr.report_id = r.current_report_id "
                      "WHERE t.reason LIKE 'Risk index ' || round(rr.risk_index, 1) || ' (' || rr.band || ')%' AND t.reason LIKE '%Suggested action:%' "
                      "AND t.reason LIKE '%Requested ' || r.access_duration_months || ' month%'") >= 1   # from the risk report and the request, not free text
    with data.connect() as d:
        assert {t: one(d, f"SELECT count(*) FROM public.{t}") for t in CATALOG} == {t: v[4] for t, v in CATALOG.items()}
        assert one(d, "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name = ANY(:legacy)".replace(":legacy", "ARRAY['samples','sequences','clinical_cases','wastewater']")) == 0
        assert one(d, "SELECT count(DISTINCT pathogen) FROM public.isolates") >= 9 and one(d, "SELECT count(DISTINCT incident_type) FROM public.lab_incidents") == 6
    assert len(out["flags"]["drift"]) == 2
    with control.connect() as c:
        from sluice_database import credentials, portal
        logins = portal.demo_logins(c)
        assert {x["role"] for x in logins} == {"admin", "researcher"}
        for x in logins:         # every saved login really signs in
            assert credentials.authenticate(c, x["email"], x["password"])[1] == x["role"]
    with control.connect() as c:
        from sluice_database import catalog
        entries = catalog.visitor_entries(c)
    assert {e["type"] for e in entries} == {"table", "database", "catalog"} and "environmental_surveillance" in next(e for e in entries if e["id"] == "overview")["text"]
