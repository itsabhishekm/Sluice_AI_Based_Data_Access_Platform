"""Chat sessions and the scheduler jobs that close them. ASSUMPTION: the idle threshold (30 minutes) is not in the design."""
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from .outbox import enqueue

IDLE_MINUTES = 30
log = get_logger("db")


def touch_session(conn: Connection, user_id: UUID, role: str, now: datetime | None = None, idle: int = IDLE_MINUTES,
                  channel: str = "chat", api_key_id: UUID | None = None) -> UUID:
    """Reuse the user's open session on this channel if it was active recently, otherwise start a new one."""
    now = now or datetime.now(UTC)
    sid = conn.execute(text("SELECT session_id FROM chat.sessions WHERE user_id = :u AND status = 'open' AND channel = :ch "
                            "AND last_active_at > :cut ORDER BY started_at DESC LIMIT 1"),
                       {"u": user_id, "ch": channel, "cut": now - timedelta(minutes=idle)}).scalar()
    if sid:
        conn.execute(text("UPDATE chat.sessions SET last_active_at = :n WHERE session_id = :s"), {"n": now, "s": sid})
        log.debug("session reused", session=str(sid)[:8], channel=channel)
        return sid
    log.step("new session started", user=str(user_id)[:8], channel=channel, role=role)
    return conn.execute(text("INSERT INTO chat.sessions (user_id, channel, role, api_key_id, started_at, last_active_at) "
                             "VALUES (:u, :ch, :r, :k, :n, :n) RETURNING session_id"),
                        {"u": user_id, "ch": channel, "r": role, "k": api_key_id, "n": now}).scalar()


def close_idle_sessions(conn: Connection, now: datetime | None = None, idle: int = IDLE_MINUTES) -> int:
    """Scheduler job (every 5 minutes): close idle sessions and emit session.closed for each, once."""
    now = now or datetime.now(UTC)
    rows = conn.execute(text("UPDATE chat.sessions SET status = 'closed', ended_at = :n, end_reason = 'idle' "
                             "WHERE status = 'open' AND last_active_at < :cut RETURNING session_id, user_id"),
                        {"n": now, "cut": now - timedelta(minutes=idle)}).all()
    for sid, uid in rows:
        payload = {"session_id": str(sid)}
        if uid:
            payload["user_id"] = str(uid)
        enqueue(conn, "session.closed", payload, key=f"close:{sid}")
        log.event("session.closed", "idle session closed and queued for the monitors", session=str(sid)[:8])
    return len(rows)


def expire_stale_requests(conn: Connection, now: datetime | None = None) -> int:
    """Scheduler job: open requests past their expiry become 'expired'."""
    now = now or datetime.now(UTC)
    return conn.execute(text("UPDATE access.access_requests SET status = 'expired', updated_at = :n "
                             "WHERE status IN ('submitted','under_review','more_info_needed') AND expires_at < :n"), {"n": now}).rowcount


def add_message(conn: Connection, session_id: UUID, sender: str, content: str) -> int:
    """Append a turn. A user message starts a new turn number; the assistant reply shares it."""
    turn = conn.execute(text("SELECT count(*) FROM chat.chat_messages WHERE session_id = :s AND sender = 'user'"), {"s": session_id}).scalar()
    turn = turn + 1 if sender == "user" else max(turn, 1)
    conn.execute(text("INSERT INTO chat.chat_messages (session_id, turn, sender, content) VALUES (:s, :t, :snd, :c)"),
                 {"s": session_id, "t": turn, "snd": sender, "c": content})
    return turn


def user_messages(conn: Connection, session_id: UUID) -> list[str]:
    return [r[0] for r in conn.execute(text("SELECT content FROM chat.chat_messages WHERE session_id = :s AND sender = 'user' ORDER BY turn"), {"s": session_id})]


def mark_processed(conn: Connection, session_id: UUID) -> bool:
    """After facts and drift checks: the session is processed and collusion is told once."""
    r = conn.execute(text("UPDATE chat.sessions SET status = 'processed' WHERE session_id = :s AND status = 'closed'"), {"s": session_id})
    if r.rowcount:
        enqueue(conn, "session.processed", {"session_id": str(session_id)}, key=f"processed:{session_id}")
        log.event("session.processed", "session processed; collusion batch will see it", session=str(session_id)[:8])
    return bool(r.rowcount)
