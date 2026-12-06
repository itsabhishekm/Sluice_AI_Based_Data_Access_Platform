"""Access-request workflow: submit, decide, grants. Every state change, its event and its audit row share one transaction."""
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from .outbox import enqueue

OPEN = ("submitted", "under_review", "more_info_needed")
SLA_DAYS = 5  # ASSUMPTION: the review SLA is not in Parts 1-8; confirm

log = get_logger("access")


def _audit(conn, actor_id, actor_type, action, target_type, target_id, detail=None):
    conn.execute(text("INSERT INTO platform.audit_log (actor_id, actor_type, action, target_type, target_id, detail) "
                      "VALUES (:a, :at, :ac, :tt, :ti, CAST(:d AS jsonb))"),
                 {"a": actor_id, "at": actor_type, "ac": action, "tt": target_type, "ti": target_id,
                  "d": json.dumps(detail or {})})


ANSWER_FIELDS = ("domain_topic_id", "domain_other", "research_interest", "why_data", "research_purpose", "intended_outputs", "goal_type",
                 "goal_detail", "recent_work_links", "works_indirect", "supervisor_name", "supervisor_email", "supervisor_relation", "collaborator_emails")
GOAL_TYPES = ("publication", "thesis", "internal_analysis", "model_training", "benchmark", "commercial_product", "other")
OUTPUTS = ("aggregates", "row_level", "export")


def save_answers(conn: Connection, request_id: UUID, a: dict, expires_at: datetime) -> None:
    """Part B of the form. Free text is kept until the request's raw-data expiry, then the row is deleted (Part 1)."""
    for k in ("research_interest", "why_data", "research_purpose", "goal_type"):
        if not str(a.get(k) or "").strip():
            raise SluiceError("step_incomplete", f"the answer '{k}' is required")
    if a["goal_type"] not in GOAL_TYPES:
        raise SluiceError("bad_request", "unknown goal type")
    outs = list(a.get("intended_outputs") or [])
    if not outs or any(o not in OUTPUTS for o in outs):
        raise SluiceError("bad_request", f"intended outputs must be a non-empty list from {list(OUTPUTS)}")
    if len(a.get("recent_work_links") or []) > 3:
        raise SluiceError("bad_request", "at most three links to recent work")
    row = {k: a.get(k) for k in ANSWER_FIELDS} | {"intended_outputs": outs, "recent_work_links": json.dumps(a.get("recent_work_links") or []),
                                                   "works_indirect": bool(a.get("works_indirect")), "collaborator_emails": [e.strip() for e in (a.get("collaborator_emails") or []) if e and e.strip()][:10]}
    conn.execute(text(
        "INSERT INTO access.request_answers (request_id, domain_topic_id, domain_other, research_interest, why_data, research_purpose, "
        "intended_outputs, goal_type, goal_detail, recent_work_links, works_indirect, supervisor_name, supervisor_email, supervisor_relation, collaborator_emails, expires_at) "
        "VALUES (:rid, :domain_topic_id, :domain_other, :research_interest, :why_data, :research_purpose, :intended_outputs, :goal_type, :goal_detail, "
        "CAST(:recent_work_links AS jsonb), :works_indirect, :supervisor_name, :supervisor_email, :supervisor_relation, :collaborator_emails, :exp)"),
        {**row, "rid": request_id, "exp": expires_at})


def profile_from_request(conn: Connection, request_id: UUID, embed_fn=None) -> dict | None:
    """The profile written at approval, built from the form without a model: what the person said, as they said it.
    Returns None when the request has no Part B answers (older requests), and then no profile or map is made.

    With `embed_fn` (texts -> (vectors, model)) the purpose the researcher described, and only that, is embedded and stored in Qdrant;
    the profile keeps the model name and a reference to the point, never the vector."""
    r = conn.execute(text("SELECT research_interest, research_purpose, goal_type, works_indirect, domain_topic_id FROM access.request_answers "
                          "WHERE request_id = :r"), {"r": request_id}).first()
    if r is None:
        return None
    prof = dict(interest_tags=[], intent_summary=r[1][:500], intent_tags=[], goal_type=r[2], knowledge_topics=[], knowledge_indirect=bool(r[3]),
                embedding_model="none", vector_refs={}, domain_topic_id=r[4])
    if embed_fn is not None and prof["intent_summary"].strip():
        stored = _store_profile_vector(conn, request_id, prof["intent_summary"], embed_fn)
        if stored:
            prof["embedding_model"], prof["vector_refs"] = stored
    return prof


def _store_profile_vector(conn: Connection, request_id: UUID, purpose: str, embed_fn) -> tuple[str, dict] | None:
    """Embeds the described purpose and puts the vector in Qdrant. A missing Qdrant or a failure only means the profile has no vector."""
    from . import near_copy  # noqa: PLC0415
    idx = near_copy.current_profiles()
    if idx is None:
        log.warn("no vector store configured: the profile is written without an embedding", request=str(request_id))
        return None
    user_id = conn.execute(text("SELECT user_id FROM access.access_requests WHERE request_id = :r"), {"r": request_id}).scalar()
    try:
        vectors, model = embed_fn([purpose])
        pid = idx.put(request_id, user_id, vectors[0], model, datetime.now(UTC))
    except Exception:  # noqa: BLE001
        log.warn("embedding or qdrant write failed: the profile is written without an embedding", request=str(request_id))
        return None
    log.tool("qdrant", "profile vector stored", request=str(request_id))
    return model, {"collection": idx.collection, "point_id": pid}


def submit_request(conn: Connection, user_id: UUID, table_ids: list[UUID], months: int, consent_version: str,
                   form_version: str, now: datetime | None = None, team_id: UUID | None = None, answers: dict | None = None,
                   kind: str = "initial") -> UUID:
    now = now or datetime.now(UTC)
    if months not in (1, 3, 6, 12):
        raise SluiceError("bad_request", "access duration must be 1, 3, 6 or 12 months")
    if not table_ids:
        raise SluiceError("step_incomplete", "choose at least one table")
    if conn.execute(text("SELECT 1 FROM access.access_requests WHERE user_id = :u AND status = ANY(:o)"),
                    {"u": user_id, "o": list(OPEN)}).first():
        raise SluiceError("request_open", "you already have an open request")
    known = {r[0] for r in conn.execute(text("SELECT table_id FROM catalog.catalog_tables WHERE table_id = ANY(:t) AND active"),
                                        {"t": list(table_ids)})}
    missing = set(table_ids) - known
    if missing:
        raise SluiceError("not_found", "a requested table does not exist", {"table_ids": sorted(str(m) for m in missing)})
    rid = conn.execute(text(
        "INSERT INTO access.access_requests (user_id, kind, supersedes_id, status, form_version, consent_version, consented_at, submitted_at, "
        "sla_due_at, expires_at, access_duration_months, team_id) "
        "VALUES (:u, :kind, (SELECT request_id FROM access.access_requests WHERE user_id = :u ORDER BY submitted_at DESC LIMIT 1), 'submitted', :fv, :cv, :now, :now, :sla, :exp, :m, :team) RETURNING request_id"),
        {"u": user_id, "kind": kind, "fv": form_version, "cv": consent_version, "now": now, "sla": now + timedelta(days=SLA_DAYS),
         "exp": now + timedelta(days=30), "m": months, "team": team_id}).scalar()
    for t in table_ids:
        conn.execute(text("INSERT INTO access.request_tables (request_id, table_id) VALUES (:r, :t)"), {"r": rid, "t": t})
    if answers is not None:
        save_answers(conn, rid, answers, now + timedelta(days=30))
    enqueue(conn, "request.submitted", {"request_id": str(rid), "user_id": str(user_id)}, key=f"submit:{rid}")
    _audit(conn, user_id, "user", "request.submitted", "access_request", rid)
    log.event("request.submitted", "access request stored; risk report queued", request=str(rid), tables=len(table_ids), months=months, has_answers=answers is not None)
    return rid


def reprofile_request(conn: Connection, request_id: UUID, admin_id: UUID, now: datetime | None = None) -> None:
    """Ask the worker to build a fresh risk report for an open request, e.g. after a model outage left checks as not_checked.
    The old report stays in the table; the request points at the new one when it is ready. Only requests still waiting for a decision."""
    now = now or datetime.now(UTC)
    row = conn.execute(text("SELECT status, user_id FROM access.access_requests WHERE request_id = :r"), {"r": request_id}).first()
    if row is None:
        raise SluiceError("not_found", "request not found")
    if row[0] not in ("submitted", "under_review"):
        raise SluiceError("bad_request", "only a request that is still waiting for a decision can be profiled again")
    enqueue(conn, "request.submitted", {"request_id": str(request_id), "user_id": str(row[1])}, key=f"reprofile:{request_id}:{int(now.timestamp() * 1000)}")
    _audit(conn, admin_id, "admin", "risk_report.rerun", "access_request", request_id, {})
    log.event("request.submitted", "profiler re-run queued by an admin", request=str(request_id), admin=str(admin_id))


def decide(conn: Connection, request_id: UUID, admin_id: UUID, outcome: str, reason_code: str,
           table_ids: list[UUID] | None = None, reason_note: str | None = None,
           report_snapshot: dict | None = None, now: datetime | None = None, profile: dict | None = None) -> UUID:
    now = now or datetime.now(UTC)
    if outcome not in ("approved", "approved_reduced", "more_info", "declined"):
        raise SluiceError("decision_required", "choose approved, approved_reduced, more_info or declined")
    if not reason_code:
        raise SluiceError("decision_required", "a reason code is required")
    req = conn.execute(text("SELECT user_id, status, access_duration_months FROM access.access_requests "
                            "WHERE request_id = :r FOR UPDATE"), {"r": request_id}).first()
    if req is None:
        raise SluiceError("not_found", "request not found")
    user_id, status, months = req
    if status not in OPEN:
        raise SluiceError("request_open", "this request has already been decided", {"status": status})
    requested = {r[0] for r in conn.execute(text("SELECT table_id FROM access.request_tables WHERE request_id = :r"), {"r": request_id})}
    granted = set(table_ids) if table_ids is not None else requested
    if outcome in ("approved", "approved_reduced"):
        if not granted:
            raise SluiceError("decision_required", "approval needs at least one table")
        if not granted <= requested and not (reason_note and reason_note.strip()):
            raise SluiceError("widening_needs_note", "granting tables beyond the request needs a note")
        if outcome == "approved_reduced" and not granted < requested:
            raise SluiceError("decision_required", "approved_reduced must grant fewer tables than requested")
        if outcome == "approved" and granted != requested and not granted > requested:
            raise SluiceError("decision_required", "use approved_reduced to grant fewer tables")
    did = conn.execute(text(
        "INSERT INTO access.decisions (subject_type, subject_id, admin_id, outcome, reason_code, reason_note, report_snapshot, decided_at) "
        "VALUES ('access_request', :s, :a, :o, :rc, :rn, CAST(:snap AS jsonb), :now) RETURNING decision_id"),
        {"s": request_id, "a": admin_id, "o": outcome, "rc": reason_code, "rn": reason_note,
         "snap": json.dumps(report_snapshot) if report_snapshot is not None else None, "now": now}).scalar()
    new_status = {"approved": "approved", "approved_reduced": "approved", "more_info": "more_info_needed", "declined": "declined"}[outcome]
    if outcome == "more_info":   # the question the applicant sees on their status page
        conn.execute(text("INSERT INTO access.request_messages (request_id, sender, body, expires_at) "
                          "SELECT :r, 'admin', :b, expires_at FROM access.access_requests WHERE request_id = :r"),
                     {"r": request_id, "b": (reason_note or reason_code).strip()})
    conn.execute(text("UPDATE access.access_requests SET status = :s, decided_at = :now, updated_at = :now WHERE request_id = :r"),
                 {"s": new_status, "now": now, "r": request_id})
    if new_status == "approved":
        ends = now + timedelta(days=30 * months)
        for t in granted:
            conn.execute(text("UPDATE access.access_grants SET revoked_at = :now, revoke_reason = 'superseded' "
                              "WHERE user_id = :u AND table_id = :t AND revoked_at IS NULL"), {"now": now, "u": user_id, "t": t})
            conn.execute(text("INSERT INTO access.access_grants (user_id, table_id, request_id, decision_id, starts_at, expires_at) "
                              "VALUES (:u, :t, :r, :d, :now, :ends)"), {"u": user_id, "t": t, "r": request_id, "d": did, "now": now, "ends": ends})
        if profile is not None:  # the profile is written only on approval and never overwritten (Part 1)
            _write_profile(conn, user_id, request_id, did, profile)
        enqueue(conn, "access.approved", {"request_id": str(request_id), "user_id": str(user_id)}, key=f"approve:{request_id}")
        conn.execute(text("UPDATE identity.users SET updated_at = :now WHERE user_id = :u"), {"now": now, "u": user_id})
    _audit(conn, admin_id, "admin", f"request.{outcome}", "access_request", request_id, {"decision_id": str(did), "reason_code": reason_code})
    log.decision(f"access request {outcome}", request=str(request_id), reason=reason_code, tables_granted=len(granted) if new_status == "approved" else 0, admin=str(admin_id))
    return did


def active_grants(conn: Connection, user_id: UUID, now: datetime | None = None) -> dict[UUID, str]:
    """table_id -> table name, for grants that are live now."""
    now = now or datetime.now(UTC)
    rows = conn.execute(text(
        "SELECT g.table_id, t.name FROM access.access_grants g JOIN catalog.catalog_tables t USING (table_id) "
        "WHERE g.user_id = :u AND g.revoked_at IS NULL AND g.starts_at <= :n AND g.expires_at > :n"), {"u": user_id, "n": now})
    return {r[0]: r[1] for r in rows}


PROFILE_KEYS = ("interest_tags", "intent_summary", "intent_tags", "goal_type", "knowledge_topics", "knowledge_indirect",
                "embedding_model", "vector_refs")


def _write_profile(conn, user_id, request_id, decision_id, p: dict) -> None:
    missing = [k for k in PROFILE_KEYS if k not in p]
    if missing:
        raise SluiceError("bad_request", f"profile is missing {missing}")
    conn.execute(text("UPDATE access.user_profiles SET status = 'superseded', superseded_at = now() WHERE user_id = :u AND status = 'active'"), {"u": user_id})
    version = conn.execute(text("SELECT coalesce(max(version), 0) + 1 FROM access.user_profiles WHERE user_id = :u"), {"u": user_id}).scalar()
    conn.execute(text(
        "INSERT INTO access.user_profiles (user_id, version, status, source_request_id, decision_id, domain_topic_id, interest_tags, intent_summary, "
        "intent_tags, goal_type, knowledge_topics, knowledge_indirect, embedding_model, vector_refs, risk_index, risk_band, confidence, component_scores) "
        "VALUES (:u, :v, 'active', :r, :d, :dt, :it, :isum, :itg, :g, :kt, :ki, :em, CAST(:vr AS jsonb), :ri, :rb, :cf, CAST(:cs AS jsonb))"),
        {"u": user_id, "v": version, "r": request_id, "d": decision_id, "dt": p.get("domain_topic_id"), "it": p["interest_tags"], "isum": p["intent_summary"],
         "itg": p["intent_tags"], "g": p["goal_type"], "kt": p["knowledge_topics"], "ki": p["knowledge_indirect"],
         "em": p["embedding_model"], "vr": json.dumps(p["vector_refs"]), "ri": p.get("risk_index"), "rb": p.get("risk_band"),
         "cf": p.get("confidence"), "cs": json.dumps(p["component_scores"]) if p.get("component_scores") else None})
