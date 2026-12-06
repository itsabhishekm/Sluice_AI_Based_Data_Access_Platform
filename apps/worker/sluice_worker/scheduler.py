"""Scheduled jobs. `run_jobs` is one pass; `due` decides which jobs are due from the last run times, so the loop can sleep cheaply."""
from datetime import UTC, datetime, timedelta

from sluice_core.logs import get_logger
from sluice_database import collusion, drift_engine, sessions, views

# ASSUMPTION: intervals follow the design notes (idle closer 5 min, window sweeper 15 min, collusion batch 15 min, grant sync).
# The grant sync interval (5 minutes) is mine.
log = get_logger("scheduler")
INTERVALS = {"idle_closer": timedelta(minutes=5), "expire_requests": timedelta(minutes=15),
             "collusion_batch": timedelta(minutes=15), "grant_sync": timedelta(minutes=5),
             "window_sweeper": timedelta(minutes=15), "collusion_nightly": timedelta(days=1)}


def due(last_run: dict[str, datetime], now: datetime) -> list[str]:
    return [j for j, every in INTERVALS.items() if j not in last_run or now - last_run[j] >= every]


def run_jobs(engine, jobs: list[str], now: datetime | None = None, judge_fn=None, explain_fn=None) -> dict:
    now = now or datetime.now(UTC)
    out: dict = {}
    for job in jobs:
        if job not in INTERVALS:
            raise ValueError(f"unknown job {job!r}")
        try:
            with log.timed("job", job=job), engine.begin() as c:   # one transaction per job, so one failing job cannot undo another
                if job == "idle_closer":
                    out[job] = sessions.close_idle_sessions(c, now)
                elif job == "expire_requests":
                    out[job] = sessions.expire_stale_requests(c, now)
                elif job == "grant_sync":
                    out[job] = views.sync_view_grants(c, now)
                elif job == "collusion_batch":
                    out[job] = collusion.run_batch(c, now, judge_fn, explain_fn)
                elif job == "collusion_nightly":
                    out[job] = collusion.nightly(c, now)
                elif job == "window_sweeper":
                    out[job] = drift_engine.sweep_windows(c, now)
            log.step("job result", job=job, result=out[job])
        except Exception as e:  # noqa: BLE001 - a failing job is logged and skipped; the next pass tries it again
            out[job] = {"error": type(e).__name__}
            log.alert("scheduled job failed and was skipped; the worker keeps going", job=job, error=type(e).__name__, reason=str(e)[:120])
    return out
