"""Flags and enforcement. A flag never acts on a user by itself: an admin decides, and an enforcement needs a decision
and a second admin's approval before it is applied (Part 1: "no decision, no enforcement")."""
import json
from datetime import UTC, datetime
from uuid import UUID

from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from .access import _audit
from .outbox import enqueue

OPEN_FLAG = ("open", "monitoring", "in_review")
DRIFT_OUTCOMES = ("benign", "needs_redeclare", "confirmed_drift", "false_positive")
COLLUSION_OUTCOMES = ("benign_collaboration", "needs_declaration", "suspected_collusion", "confirmed_collusion", "false_positive")

log = get_logger("monitor")


def decide_flag(conn: Connection, kind: str, flag_id: UUID, admin_id: UUID, outcome: str, reason_code: str,
                note: str | None = None, now: datetime | None = None) -> UUID:
    now = now or datetime.now(UTC)
    table, subject, allowed = (("monitor.drift_flags", "drift_flag", DRIFT_OUTCOMES) if kind == "drift"
                               else ("monitor.collusion_flags", "collusion_flag", COLLUSION_OUTCOMES))
    if outcome not in allowed or not reason_code:
        raise SluiceError("decision_required", f"outcome must be one of {list(allowed)} and a reason code is required")
    row = conn.execute(text(f"SELECT status FROM {table} WHERE flag_id = :f FOR UPDATE"), {"f": flag_id}).first()  # noqa: S608
    if row is None:
        raise SluiceError("not_found", "flag not found")
    if row[0] == "closed":
        raise SluiceError("request_open", "this flag is already closed")
    did = conn.execute(text("INSERT INTO access.decisions (subject_type, subject_id, admin_id, outcome, reason_code, reason_note, decided_at) "
                            "VALUES (:t, :s, :a, :o, :rc, :n, :now) RETURNING decision_id"),
                       {"t": subject, "s": flag_id, "a": admin_id, "o": outcome, "rc": reason_code, "n": note, "now": now}).scalar()
    conn.execute(text(f"UPDATE {table} SET status = 'closed', verdict = :v, decision_id = :d, reviewer = :a, closed_at = :now "  # noqa: S608
                      "WHERE flag_id = :f"), {"v": outcome, "d": did, "a": admin_id, "now": now, "f": flag_id})
    _audit(conn, admin_id, "admin", f"{subject}.{outcome}", subject, flag_id, {"decision_id": str(did)})
    log.decision(f"{kind} flag closed by an admin verdict", flag=str(flag_id), outcome=outcome, reason=reason_code, admin=str(admin_id))
    if kind == "drift" and outcome == "needs_redeclare":   # drift design 11.4: the user redeclares and the map builder runs again
        conn.execute(text("INSERT INTO monitor.map_expansion_proposals (map_id, user_id, evidence) SELECT map_id, user_id, CAST(:e AS jsonb) FROM monitor.drift_flags WHERE flag_id = :f"),
                     {"e": json.dumps({"reason": "needs_redeclare", "flag_id": str(flag_id)}), "f": flag_id})
    return did


# --- enforcement -----------------------------------------------------------------------------

def request_enforcement(conn: Connection, user_id: UUID, action: str, decision_id: UUID, admin_id: UUID,
                        reason: str | None = None) -> UUID:
    if action not in ("throttle", "suspend", "redeclare"):
        raise SluiceError("bad_request", "unknown enforcement action")
    eid = conn.execute(text("INSERT INTO platform.user_enforcements (user_id, action, decision_id, requested_by, reason) "
                            "VALUES (:u, :a, :d, :r, :why) RETURNING enforcement_id"),
                       {"u": user_id, "a": action, "d": decision_id, "r": admin_id, "why": reason}).scalar()
    _audit(conn, admin_id, "admin", "enforcement.requested", "enforcement", eid, {"action": action})
    return eid


def approve_enforcement(conn: Connection, enforcement_id: UUID, admin_id: UUID, approve: bool = True) -> None:
    row = conn.execute(text("SELECT requested_by, status FROM platform.user_enforcements WHERE enforcement_id = :e FOR UPDATE"),
                       {"e": enforcement_id}).first()
    if row is None:
        raise SluiceError("not_found", "enforcement not found")
    if row[0] == admin_id:
        log.decision("enforcement approval refused: the requester cannot approve their own request", enforcement=str(enforcement_id))
        raise SluiceError("same_admin", "a different admin must approve this enforcement")
    if row[1] != "pending":
        raise SluiceError("request_open", "this enforcement is no longer pending", {"status": row[1]})
    new = "approved" if approve else "rejected"
    conn.execute(text("UPDATE platform.user_enforcements SET status = :s, status_changed_at = now() WHERE enforcement_id = :e"),
                 {"s": new, "e": enforcement_id})
    _audit(conn, admin_id, "admin", f"enforcement.{new}", "enforcement", enforcement_id)
    log.decision(f"enforcement {new} by a second admin", enforcement=str(enforcement_id), admin=str(admin_id))
    if approve:
        enqueue(conn, "enforcement.requested", {"enforcement_id": str(enforcement_id), "user_id": str(
            conn.execute(text("SELECT user_id FROM platform.user_enforcements WHERE enforcement_id = :e"), {"e": enforcement_id}).scalar())},
            key=f"enforce:{enforcement_id}")


def mark_applied(conn: Connection, enforcement_id: UUID, action_store_ref: str) -> bool:
    """Callback from the action store. Idempotent: the same ref twice changes nothing. Only approved rows can be applied."""
    r = conn.execute(text("UPDATE platform.user_enforcements SET status = 'applied', action_store_ref = :ref, status_changed_at = now() "
                          "WHERE enforcement_id = :e AND status = 'approved'"), {"e": enforcement_id, "ref": action_store_ref})
    if r.rowcount:
        _audit(conn, None, "system", "enforcement.applied", "enforcement", enforcement_id)
        log.decision("enforcement APPLIED through the action store", enforcement=str(enforcement_id), ref=action_store_ref)
    return bool(r.rowcount)


def lift_enforcement(conn: Connection, enforcement_id: UUID, admin_id: UUID) -> None:
    r = conn.execute(text("UPDATE platform.user_enforcements SET status = 'lifted', lifted_at = now(), lifted_by = :a, status_changed_at = now() "
                          "WHERE enforcement_id = :e AND status = 'applied'"), {"e": enforcement_id, "a": admin_id})
    if not r.rowcount:
        raise SluiceError("not_found", "no applied enforcement to lift")
    _audit(conn, admin_id, "admin", "enforcement.lifted", "enforcement", enforcement_id)


def applied_actions(conn: Connection, user_id: UUID) -> set[str]:
    return {r[0] for r in conn.execute(text("SELECT action FROM platform.user_enforcements WHERE user_id = :u AND status = 'applied'"), {"u": user_id})}


def enforcement_action(conn: Connection, enforcement_id: UUID) -> str:
    return conn.execute(text("SELECT action FROM platform.user_enforcements WHERE enforcement_id = :e"), {"e": enforcement_id}).scalar()


def list_enforcements(conn: Connection, status: str | None = None) -> list[dict]:
    rows = conn.execute(text("SELECT enforcement_id, user_id, action, status, requested_by, requested_at, reason FROM platform.user_enforcements "
                             "WHERE (CAST(:s AS text) IS NULL OR status = CAST(:s AS text)) ORDER BY requested_at DESC LIMIT 200"), {"s": status})
    return [dict(r._mapping) for r in rows]
