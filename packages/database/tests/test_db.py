import os
import threading
import uuid
from datetime import timedelta

import pytest
from alembic import command
from alembic.config import Config
from sluice_database import outbox
from sluice_database.settings import NotConfigured, get_setting
from sqlalchemy import create_engine, text

URL = os.environ.get("SLUICE_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SLUICE_TEST_DATABASE_URL is not set")


@pytest.fixture(scope="module")
def engine():
    from pathlib import Path
    sql = Path(__file__).resolve().parents[3] / "database" / "migrations"
    os.environ["SLUICE_DATABASE_URL"] = URL
    cfg = Config(str(sql / "alembic.ini"))
    cfg.set_main_option("script_location", str(sql))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return create_engine(URL)


def ev():
    return {"request_id": str(uuid.uuid4()), "user_id": str(uuid.uuid4())}


def test_settings_null_raises_and_seeded_reads(engine):
    with engine.connect() as c:
        assert get_setting(c, "k_small_cohort") == 10
        with pytest.raises(NotConfigured):
            get_setting(c, "view_max_rows")
        with pytest.raises(NotConfigured):
            get_setting(c, "no_such_key")


def test_duplicate_event_key_is_dropped(engine):
    with engine.begin() as c:
        p = ev()
        assert outbox.enqueue(c, "request.submitted", p, key="dup-1") is True
        assert outbox.enqueue(c, "request.submitted", p, key="dup-1") is False


def test_claim_complete_and_queue_routing(engine):
    with engine.begin() as c:
        outbox.enqueue(c, "request.submitted", ev(), key="route-1")
    with engine.begin() as c:
        assert outbox.claim(c, "drift", "w1") == []
        got = outbox.claim(c, "access", "w1")
        assert any(g["key"] == "route-1" for g in got)
        for g in got:
            outbox.complete(c, g["event_id"])
    with engine.begin() as c:
        assert outbox.claim(c, "access", "w2") == []


def test_two_workers_never_claim_the_same_event(engine):
    with engine.begin() as c:
        c.execute(text("DELETE FROM platform.event_outbox"))
        for i in range(20):
            outbox.enqueue(c, "session.closed", {"session_id": str(uuid.uuid4())}, key=f"s{i}")
    results: dict[str, list] = {}

    def work(name):
        with engine.begin() as c:
            results[name] = [g["event_id"] for g in outbox.claim(c, "drift", name, limit=20)]
    ts = [threading.Thread(target=work, args=(n,)) for n in ("a", "b", "c")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    all_ids = [i for v in results.values() for i in v]
    assert len(all_ids) == 20 and len(set(all_ids)) == 20


def test_killed_worker_event_is_reclaimed(engine):
    with engine.begin() as c:
        c.execute(text("DELETE FROM platform.event_outbox"))
        outbox.enqueue(c, "session.closed", {"session_id": str(uuid.uuid4())}, key="kill-1")
    with engine.begin() as c:
        assert len(outbox.claim(c, "drift", "dead-worker")) == 1   # claimed, never completed
    with engine.begin() as c:
        assert outbox.claim(c, "drift", "w2") == []                # still leased
        c.execute(text("UPDATE platform.event_outbox SET claimed_at = now() - interval '10 minutes'"))
        assert outbox.reap_expired(c, timedelta(minutes=5)) == 1
        again = outbox.claim(c, "drift", "w2")
        assert len(again) == 1 and again[0]["attempts"] == 2


def test_invalid_payload_is_rejected_before_insert(engine):
    with engine.begin() as c, pytest.raises(ValueError):
        outbox.enqueue(c, "request.submitted", {"request_id": "not-a-uuid", "user_id": "x"}, key="bad")
