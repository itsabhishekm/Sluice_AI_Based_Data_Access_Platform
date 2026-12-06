"""Transactional outbox (Part 3). Enqueue in the caller's transaction, claim with SKIP LOCKED.

Queues are not a column: each queue serves a fixed set of topics (QUEUE_TOPICS).
ASSUMPTION: the topic-to-queue mapping below follows Part 3's six queues; confirm against it.
"""
import json
from datetime import timedelta

from sluice_contracts.events import validate_payload
from sqlalchemy import Connection, text

QUEUE_TOPICS: dict[str, list[str]] = {
    "access": ["request.submitted", "redeclare.submitted", "access.approved"],
    "drift": ["session.closed", "session.facts_ready", "view.changed"],
    "collusion": ["session.processed"],
    "views": ["view.requested", "view.created", "view.updated"],
    "enforce": ["enforcement.requested"],
    "scheduler": [],
}


def enqueue(conn: Connection, topic: str, payload: dict, key: str) -> bool:
    """Insert an event. Returns False when (topic, key) already exists, so a duplicate is dropped."""
    data = validate_payload(topic, payload)
    r = conn.execute(text(
        "INSERT INTO platform.event_outbox (topic, key, payload) VALUES (:t, :k, CAST(:p AS jsonb)) "
        "ON CONFLICT (topic, key) DO NOTHING RETURNING event_id"),
        {"t": topic, "k": key, "p": json.dumps(data)})
    return r.first() is not None


def claim(conn: Connection, queue: str, worker: str, limit: int = 10):
    """Claim ready events of one queue. Two workers never get the same row."""
    topics = QUEUE_TOPICS[queue]
    rows = conn.execute(text(
        "UPDATE platform.event_outbox SET claimed_by = :w, claimed_at = now(), attempts = attempts + 1 "
        "WHERE event_id IN (SELECT event_id FROM platform.event_outbox WHERE topic = ANY(:topics) "
        "AND done_at IS NULL AND claimed_at IS NULL AND available_at <= now() "
        "ORDER BY event_id FOR UPDATE SKIP LOCKED LIMIT :n) "
        "RETURNING event_id, topic, key, payload, attempts"),
        {"w": worker, "topics": topics, "n": limit})
    return [dict(r._mapping) for r in rows]


def complete(conn: Connection, event_id: int) -> None:
    conn.execute(text("UPDATE platform.event_outbox SET done_at = now() WHERE event_id = :i"), {"i": event_id})


def reap_expired(conn: Connection, lease: timedelta = timedelta(minutes=5)) -> int:
    """Release events whose worker died (claimed longer than the lease, never done)."""
    r = conn.execute(text(
        "UPDATE platform.event_outbox SET claimed_by = NULL, claimed_at = NULL "
        "WHERE done_at IS NULL AND claimed_at < now() - make_interval(secs => :s)"),
        {"s": lease.total_seconds()})
    return r.rowcount


def release_for_retry(conn: Connection, event_id: int, delay_seconds: int = 30) -> None:
    """After a handler failure: drop the claim and delay the next try."""
    conn.execute(text("UPDATE platform.event_outbox SET claimed_by = NULL, claimed_at = NULL, "
                      "available_at = now() + make_interval(secs => :d) WHERE event_id = :e"), {"e": event_id, "d": delay_seconds})
