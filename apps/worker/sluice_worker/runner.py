"""Drain loop. One transaction per event: claim, handle, complete. If the handler raises, the transaction rolls back and
the event stays unclaimed, so it is retried. After `max_attempts` it stays in the table for an admin to look at."""
from sluice_core.logs import get_logger
from sluice_database import outbox

log = get_logger("outbox")


def run_once(engine, queue: str, worker: str, handlers: dict, limit: int = 10, max_attempts: int = 5) -> dict[str, int]:
    done = failed = 0
    with engine.begin() as c:
        events = outbox.claim(c, queue, worker, limit)
    for ev in events:
        if ev["attempts"] > max_attempts:
            log.alert("event exceeded its attempts; left for an admin", event=ev["event_id"], topic=ev["topic"], max_attempts=max_attempts)
            failed += 1
            continue
        handler = handlers.get(ev["topic"])
        log.event(ev["topic"], "event claimed", queue=queue, event=ev["event_id"], attempt=ev["attempts"], handled=handler is not None)
        try:
            with engine.begin() as c:
                if handler:
                    handler(c, ev["payload"])
                outbox.complete(c, ev["event_id"])
            done += 1
            log.event(ev["topic"], "event done", event=ev["event_id"])
        except Exception:  # noqa: BLE001
            log.exception("handler failed; the claim is released for a retry", event=ev["event_id"], topic=ev["topic"])
            with engine.begin() as c:   # release the claim so another pass retries
                outbox.release_for_retry(c, ev["event_id"])
            failed += 1
    return {"done": done, "failed": failed}
