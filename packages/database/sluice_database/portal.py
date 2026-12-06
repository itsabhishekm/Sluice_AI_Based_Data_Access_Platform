"""Reads and small writes behind the visitor explorer, the researcher pages and the admin pages.
Everything here reads catalog.*, access.*, identity.*, workspace.* or monitor.* in the control plane. The only data-plane read is sample_rows."""
import re
from datetime import UTC, datetime
from uuid import UUID

from sluice_core.errors import SluiceError
from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

from .access import OPEN, _audit

log = get_logger("portal")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
SENS = {0: "low", 1: "low", 2: "moderate", 3: "sensitive"}
ROLES = ("student", "postdoc", "faculty", "industry", "independent")


def _iso(t):
    return t.isoformat() if t else None


# ---- catalog: what a visitor may browse, and what the access form offers -------------------------------------------------

def visitor_catalog(conn: Connection) -> dict:
    """Databases, tables and columns with their descriptions. Metadata only: no data value can come out of this."""
    dbs: dict = {}
    for r in conn.execute(text("SELECT database_id, name, description FROM catalog.catalog_databases ORDER BY name")):
        dbs[r[0]] = {"name": r[1], "description": r[2], "tables": []}
    tabs: dict = {}
    for r in conn.execute(text(
            "SELECT t.table_id, t.database_id, t.name, t.description, t.record_grain, t.example_questions, t.row_estimate, t.active, "
            "       coalesce(s.sensitivity, 'low') FROM catalog.catalog_tables t LEFT JOIN catalog.table_sensitivity s USING (table_id) "
            "WHERE t.visitor_visible ORDER BY t.name")):
        t = {"name": r[2], "description": r[3], "record_grain": r[4], "example_questions": list(r[5] or []), "row_estimate": r[6],
             "active": r[7], "sensitivity": r[8], "columns": []}
        tabs[r[0]] = t
        if r[1] in dbs:
            dbs[r[1]]["tables"].append(t)
    for r in conn.execute(text("SELECT table_id, name, data_type, description, tier FROM catalog.catalog_columns ORDER BY name")):
        if r[0] in tabs:
            tabs[r[0]]["columns"].append({"name": r[1], "type": r[2], "description": r[3], "sensitivity": SENS.get(r[4], "low")})
    out = [dict(db, active=any(t["active"] for t in db["tables"])) for db in dbs.values() if db["tables"]]
    return {"databases": out}


def dataset_choices(conn: Connection) -> list[dict]:
    """The tables a researcher can tick on the access form, with sensitivity and size."""
    rows = conn.execute(text(
        "SELECT t.table_id, d.name, t.name, t.description, t.record_grain, t.row_estimate, coalesce(s.sensitivity, 'low') "
        "FROM catalog.catalog_tables t JOIN catalog.catalog_databases d USING (database_id) "
        "LEFT JOIN catalog.table_sensitivity s USING (table_id) WHERE t.active ORDER BY d.name, t.name"))
    return [dict(table_id=str(a), database=b, name=c, description=d, record_grain=e, row_estimate=f, sensitivity=g) for a, b, c, d, e, f, g in rows]


def topics(conn: Connection) -> list[dict]:
    return [dict(topic_id=str(a), name=b) for a, b in conn.execute(text("SELECT topic_id, name FROM catalog.topics WHERE status = 'active' ORDER BY name"))]


# ---- the researcher's own profile (collected only: nothing is verified here) --------------------------------------------------

PROFILE_FIELDS = ("full_name", "phone", "person_role", "affiliation_org", "affiliation_dept", "orcid", "profile_url")


def get_profile(conn: Connection, user_id: UUID) -> dict:
    r = conn.execute(text("SELECT email::text, full_name, phone, person_role, affiliation_org, affiliation_dept, orcid, profile_url "
                          "FROM identity.users WHERE user_id = :u"), {"u": user_id}).first()
    if r is None:
        raise SluiceError("not_found", "user not found")
    return dict(email=r[0], full_name=r[1], phone=r[2], person_role=r[3], affiliation_org=r[4], affiliation_dept=r[5], orcid=r[6], profile_url=r[7])


def update_profile(conn: Connection, user_id: UUID, fields: dict) -> dict:
    clean = {k: (str(v).strip() or None) if v is not None else None for k, v in fields.items() if k in PROFILE_FIELDS}
    if "full_name" in clean and not clean["full_name"]:
        raise SluiceError("bad_request", "a name is required")
    if clean.get("person_role") and clean["person_role"] not in ROLES:
        raise SluiceError("bad_request", f"role must be one of {list(ROLES)}")
    if clean:
        sets = ", ".join(f"{k} = :{k}" for k in clean)
        conn.execute(text(f"UPDATE identity.users SET {sets}, updated_at = now() WHERE user_id = :u"), {**clean, "u": user_id})  # noqa: S608
        _audit(conn, user_id, "user", "profile.updated", "user", user_id, {"fields": sorted(clean)})
    return get_profile(conn, user_id)


# ---- the researcher's own request: status, history, questions ------------------------------------------------------------------

def _latest(conn: Connection, user_id: UUID, lock: bool = False):
    return conn.execute(text(
        "SELECT request_id, kind, status, submitted_at, sla_due_at, access_duration_months, decided_at, current_report_id, expires_at "
        f"FROM access.access_requests WHERE user_id = :u ORDER BY submitted_at DESC LIMIT 1 {'FOR UPDATE' if lock else ''}"), {"u": user_id}).first()


def my_request(conn: Connection, user_id: UUID) -> dict | None:
    r = _latest(conn, user_id)
    if r is None:
        return None
    rid = r[0]
    version = conn.execute(text("SELECT count(*) FROM access.access_requests WHERE user_id = :u"), {"u": user_id}).scalar()
    tables = [dict(table_id=str(a), name=b, database=c) for a, b, c in conn.execute(text(
        "SELECT t.table_id, t.name, d.name FROM access.request_tables rt JOIN catalog.catalog_tables t USING (table_id) "
        "JOIN catalog.catalog_databases d USING (database_id) WHERE rt.request_id = :r ORDER BY t.name"), {"r": rid})]
    dec = conn.execute(text("SELECT outcome, reason_code, reason_note, decided_at FROM access.decisions WHERE subject_type = 'access_request' "
                            "AND subject_id = :r ORDER BY decided_at DESC LIMIT 1"), {"r": rid}).first()
    grants = [dict(table=a, expires_at=_iso(b)) for a, b in conn.execute(text(
        "SELECT t.name, g.expires_at FROM access.access_grants g JOIN catalog.catalog_tables t USING (table_id) "
        "WHERE g.request_id = :r AND g.revoked_at IS NULL ORDER BY t.name"), {"r": rid})]
    msgs = [dict(sender=a, body=b, at=_iso(c)) for a, b, c in conn.execute(text(
        "SELECT sender, body, created_at FROM access.request_messages WHERE request_id = :r ORDER BY created_at"), {"r": rid})]
    history = [dict(at=_iso(r[3]), who="You", text="Submitted the access request.")]
    if r[7] is not None:
        gen = conn.execute(text("SELECT generated_at FROM access.risk_reports WHERE report_id = :r"), {"r": r[7]}).scalar()
        history.append(dict(at=_iso(gen), who="Profiler", text="Verification and profiler finished. The report is ready for review."))
    history += [dict(at=m["at"], who="Admin" if m["sender"] == "admin" else "You", text=("Asked: " if m["sender"] == "admin" else "Replied: ") + m["body"]) for m in msgs]
    if dec:
        history.append(dict(at=_iso(dec[3]), who="Admin", text={"approved": "Approved at the requested scope.", "approved_reduced": "Approved a reduced scope.",
                                                                   "more_info": "Asked for more information.", "declined": "Declined the request."}.get(dec[0], dec[0])))
    history.sort(key=lambda h: h["at"] or "")
    ap = conn.execute(text("SELECT status, appeal_text, submitted_at, reviewer_note FROM access.request_appeals WHERE request_id = :r ORDER BY submitted_at DESC LIMIT 1"), {"r": rid}).first()
    appeal_row = None if ap is None else dict(status=ap[0], text=ap[1], submitted_at=_iso(ap[2]), note=ap[3])
    if ap:
        history.append(dict(at=_iso(ap[2]), who="You", text="Appealed the decision."))
        history.sort(key=lambda h: h["at"] or "")
    question = next((m["body"] for m in reversed(msgs) if m["sender"] == "admin"), None) if r[2] == "more_info_needed" else None
    return dict(request_id=str(rid), kind=r[1], status=r[2], version=version, submitted_at=_iso(r[3]), sla_due_at=_iso(r[4]), months=r[5],
                decided_at=_iso(r[6]), report_ready=r[7] is not None, tables=tables, question=question, grants=grants, history=history,
                decision=None if not dec else dict(outcome=dec[0], reason_code=dec[1], note=dec[2], decided_at=_iso(dec[3])),
                appeal=appeal_row)


def reply_to_question(conn: Connection, user_id: UUID, body: str) -> None:
    body = body.strip()
    if len(body) < 10:
        raise SluiceError("bad_request", "write at least a sentence")
    r = _latest(conn, user_id, lock=True)
    if r is None or r[2] != "more_info_needed":
        raise SluiceError("request_open", "there is no open question to answer")
    conn.execute(text("INSERT INTO access.request_messages (request_id, sender, body, expires_at) VALUES (:r, 'user', :b, :e)"), {"r": r[0], "b": body, "e": r[8]})
    conn.execute(text("UPDATE access.access_requests SET status = 'under_review', updated_at = now() WHERE request_id = :r"), {"r": r[0]})
    _audit(conn, user_id, "user", "request.replied", "access_request", r[0])
    log.decision("applicant answered the admin's question; request back under review", request=str(r[0]))


def appeal(conn: Connection, user_id: UUID, body: str) -> None:
    """One appeal per declined decision, stored in access.request_appeals. A different admin reviews it (enforced by a trigger)."""
    body = body.strip()
    if len(body) < 10:
        raise SluiceError("bad_request", "write a sentence or two")
    r = _latest(conn, user_id, lock=True)
    if r is None or r[2] != "declined":
        raise SluiceError("request_open", "only a declined request can be appealed")
    did = conn.execute(text("SELECT decision_id FROM access.decisions WHERE subject_type = 'access_request' AND subject_id = :r AND outcome = 'declined' "
                            "ORDER BY decided_at DESC LIMIT 1"), {"r": r[0]}).scalar()
    if did is None:
        raise SluiceError("not_found", "no decline to appeal")
    if conn.execute(text("SELECT 1 FROM access.request_appeals WHERE decision_id = :d"), {"d": did}).first():
        raise SluiceError("request_open", "this decision has already been appealed")
    conn.execute(text("INSERT INTO access.request_appeals (request_id, decision_id, appeal_text, expires_at) VALUES (:r, :d, :b, :e)"),
                 {"r": r[0], "d": did, "b": body, "e": r[8]})
    _audit(conn, user_id, "user", "request.appealed", "access_request", r[0])
    log.decision("applicant appealed a declined request", request=str(r[0]))


def can_resubmit(conn: Connection, user_id: UUID) -> bool:
    r = _latest(conn, user_id)
    return r is None or r[2] not in OPEN


# ---- views: history, deactivation, key rotation, and the builder's sample ------------------------------------------------------

def view_history(conn: Connection, user_id: UUID, view_id: UUID) -> dict:
    v = conn.execute(text("SELECT name, status, current_version FROM workspace.views WHERE view_id = :v AND user_id = :u"), {"v": view_id, "u": user_id}).first()
    if v is None:
        raise SluiceError("not_found", "view not found")
    vers = []
    for ver, rl, est, why, at, definition in conn.execute(text(
            "SELECT version, row_limit, est_rows, reason, created_at, definition FROM workspace.view_versions WHERE view_id = :v ORDER BY version"), {"v": view_id}):
        cols = [dict(table=a, name=b, tier=c) for a, b, c in conn.execute(text(
            "SELECT t.name, col.name, col.tier FROM workspace.view_version_columns vc JOIN catalog.catalog_columns col USING (column_id) "
            "JOIN catalog.catalog_tables t ON t.table_id = col.table_id WHERE vc.view_id = :v AND vc.version = :n ORDER BY t.name, col.name"), {"v": view_id, "n": ver})]
        vers.append(dict(version=ver, row_limit=rl, est_rows=est, reason=why, saved_at=_iso(at), columns=cols, filters=(definition or {}).get("filters", [])))
    return dict(view_id=str(view_id), name=v[0], status=v[1], current_version=v[2], versions=vers)


def deactivate_view(conn: Connection, user_id: UUID, view_id: UUID) -> None:
    r = conn.execute(text("UPDATE workspace.views SET status = 'retired', retired_at = now() WHERE view_id = :v AND user_id = :u AND status <> 'retired'"),
                     {"v": view_id, "u": user_id})
    if not r.rowcount:
        raise SluiceError("not_found", "no active view to deactivate")
    conn.execute(text("UPDATE workspace.api_keys SET status = 'revoked', revoked_at = now(), revoked_by = :u WHERE view_id = :v AND status = 'active'"), {"u": user_id, "v": view_id})
    _audit(conn, user_id, "user", "view.retired", "view", view_id)
    log.decision("view deactivated; its API key revoked", view=str(view_id))


def active_key_for_view(conn: Connection, user_id: UUID, view_id: UUID) -> UUID | None:
    return conn.execute(text("SELECT key_id FROM workspace.api_keys WHERE view_id = :v AND user_id = :u AND status = 'active'"), {"v": view_id, "u": user_id}).scalar()


def sample_rows(control: Connection, data, user_id: UUID, column_ids: list[UUID], n: int = 12) -> dict:
    """A small masked preview for the view builder. Only columns from tables the user is granted; tier-3 values are never read, they show as masked."""
    if not column_ids:
        return {"columns": [], "rows": [], "estimated_rows": 0, "note": "Tick a column to see sample rows."}
    cols = control.execute(text(
        "SELECT col.column_id, t.table_id, t.name, col.name, col.tier, t.row_estimate FROM catalog.catalog_columns col JOIN catalog.catalog_tables t USING (table_id) "
        "WHERE col.column_id = ANY(:c)"), {"c": column_ids}).all()
    granted = {r[0] for r in control.execute(text("SELECT table_id FROM access.access_grants WHERE user_id = :u AND revoked_at IS NULL AND expires_at > now()"), {"u": user_id})}
    if any(c[1] not in granted for c in cols):
        raise SluiceError("forbidden", "a column is outside your granted tables")
    tables = {c[2] for c in cols}
    est = max((c[5] or 0) for c in cols)
    names = [f"{c[2]}.{c[3]}" for c in cols]
    if len(tables) > 1:
        return {"columns": names, "rows": [], "estimated_rows": est, "note": "The platform joins these tables when the view is built. A preview of joined tables is not shown."}
    if data is None:
        return {"columns": names, "rows": [], "estimated_rows": est, "note": "The data plane is not connected, so there is no preview."}
    table = next(iter(tables))
    readable = [c for c in cols if c[4] < 3]
    if not _IDENT.match(table) or any(not _IDENT.match(c[3]) for c in readable):
        raise SluiceError("bad_request", "unusable column name")
    n = max(1, min(int(n), 20))
    rows: list[dict] = [{} for _ in range(n)]
    if readable:
        sql = f'SELECT {", ".join(chr(34) + c[3] + chr(34) for c in readable)} FROM public."{table}" LIMIT {n}'  # noqa: S608
        with data.connect() as dc:
            dc.execute(text("SET TRANSACTION READ ONLY"))
            rows = [dict(r) for r in dc.execute(text(sql)).mappings().all()]
            dc.rollback()
    out = [{f"{table}.{c[3]}": ("masked" if c[4] >= 3 else row.get(c[3])) for c in cols} for row in rows]
    return {"columns": names, "rows": out, "estimated_rows": est, "note": "A simulated, masked preview. Sensitive columns are never read."}


def now() -> datetime:
    return datetime.now(UTC)


def demo_logins(conn: Connection) -> list[dict]:
    """The demo accounts the mock-data seed saved (email, name, role, password). Empty when the seed has not run."""
    return conn.execute(text("SELECT value FROM platform.platform_settings WHERE key = 'demo_logins'")).scalar() or []
