"""A slow or failing scheduled job must not stop the worker, and every step must leave a trace in the logs."""
import logging
from contextlib import contextmanager

import pytest
from sluice_core.logs import get_logger
from sluice_database.engine import make_engine
from sluice_worker import scheduler


class _Engine:
    @contextmanager
    def begin(self):
        yield object()


def test_failing_job_is_logged_and_skipped_and_the_next_job_still_runs(monkeypatch, caplog):
    monkeypatch.setattr(scheduler.sessions, "close_idle_sessions", lambda c, now: (_ for _ in ()).throw(RuntimeError("lock timeout")))
    monkeypatch.setattr(scheduler.views, "sync_view_grants", lambda c, now: {"suspended": 0, "restored": 0})
    with caplog.at_level(logging.DEBUG, logger="sluice"):
        out = scheduler.run_jobs(_Engine(), ["idle_closer", "grant_sync"])
    assert out["idle_closer"] == {"error": "RuntimeError"}
    assert out["grant_sync"] == {"suspended": 0, "restored": 0}
    assert any("scheduled job failed" in r.getMessage() for r in caplog.records)


def test_unknown_job_is_still_an_error():
    with pytest.raises(ValueError):
        scheduler.run_jobs(_Engine(), ["nope"])


def test_timed_logs_start_and_done_with_milliseconds_and_failure(caplog):
    log = get_logger("profiler")
    with caplog.at_level(logging.DEBUG, logger="sluice"):
        with log.timed("step one", request="r1"):
            pass
        with pytest.raises(ValueError), log.timed("step two"):
            raise ValueError("boom")
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs[:2] == ["step one: start", "step one: done"]
    assert "ms" in caplog.records[1].sluice_details
    assert "step two: FAILED" in msgs


def test_guarded_engine_sets_lock_and_statement_timeouts(monkeypatch):
    from sluice_database import engine as eng
    seen = []
    monkeypatch.setattr(eng, "create_engine", lambda url, **kw: seen.append(kw) or object())
    monkeypatch.setenv("SLUICE_DB_LOCK_TIMEOUT_MS", "7000")
    make_engine("postgresql+psycopg://u:p@localhost/db", guarded=True)
    make_engine("postgresql+psycopg://u:p@localhost/db")
    assert "lock_timeout=7000" in seen[0]["connect_args"]["options"] and "statement_timeout=120000" in seen[0]["connect_args"]["options"]
    assert "connect_args" not in seen[1]
