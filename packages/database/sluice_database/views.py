"""Saved views and their build state. A view is saved as versions; the build itself happens in the worker (view.requested)."""
import json
from datetime import UTC, datetime
from uuid import UUID

from sluice_contracts.views import ViewDefinition
from sluice_core.errors import SluiceError
from sqlalchemy import Connection, text

from .access import _audit
from .outbox import enqueue


def save_view(conn: Connection, user_id: UUID, name: str, d: ViewDefinition, reason: str | None = None,
              now: datetime | None = None) -> tuple[UUID, int, bool]:
    """Returns (view_id, version, changed). Saving an identical definition again changes nothing."""
    now = now or datetime.now(UTC)
    if not name.strip():
        raise SluiceError("bad_request", "a view needs a name")
    profile = conn.execute(text("SELECT profile_id FROM access.user_profiles WHERE user_id = :u AND status = 'active'"), {"u": user_id}).scalar()
    if profile is None:
        raise SluiceError("step_incomplete", "you need an approved profile before you can save a view")
    row = conn.execute(text("SELECT view_id, current_version FROM workspace.views WHERE user_id = :u AND name = :n FOR UPDATE"),
                       {"u": user_id, "n": name}).first()
    h = d.def_hash()
    if row:
        view_id, cur = row
        if conn.execute(text("SELECT def_hash FROM workspace.view_versions WHERE view_id = :v AND version = :c"), {"v": view_id, "c": cur}).scalar() == h:
            return view_id, cur, False
        reason = (reason or "").strip() or "Edited by the researcher"   # the researcher is not asked to explain an edit; every version is still recorded
        version = cur + 1
        conn.execute(text("UPDATE workspace.views SET current_version = :v, status = 'draft' WHERE view_id = :i"), {"v": version, "i": view_id})
    else:
        view_id = conn.execute(text("INSERT INTO workspace.views (user_id, profile_id, name, status, created_at) VALUES (:u, :p, :n, 'draft', :now) RETURNING view_id"),
                               {"u": user_id, "p": profile, "n": name, "now": now}).scalar()
        version = 1
    conn.execute(text("INSERT INTO workspace.view_versions (view_id, version, definition, def_hash, row_limit, reason, saved_by, created_at) "
                      "VALUES (:v, :ver, CAST(:d AS jsonb), :h, :rl, :why, :u, :now)"),
                 {"v": view_id, "ver": version, "d": json.dumps(d.canonical()), "h": h, "rl": d.row_limit, "why": reason, "u": user_id, "now": now})
    for c in d.columns:
        conn.execute(text("INSERT INTO workspace.view_version_columns (view_id, version, column_id, justification) VALUES (:v, :ver, :c, :j)"),
                     {"v": view_id, "ver": version, "c": c.column_id, "j": c.justification})
    _audit(conn, user_id, "user", "view.saved", "view", view_id, {"version": version})
    enqueue(conn, "view.changed", {"view_id": str(view_id), "version": version, "user_id": str(user_id)}, key=f"view-changed:{view_id}:{version}")
    return view_id, version, True


def request_build(conn: Connection, view_id: UUID, user_id: UUID) -> None:
    row = conn.execute(text("SELECT current_version, status FROM workspace.views WHERE view_id = :v AND user_id = :u FOR UPDATE"),
                       {"v": view_id, "u": user_id}).first()
    if row is None:
        raise SluiceError("not_found", "view not found")
    version, status = row
    if status == "building":
        return
    conn.execute(text("UPDATE workspace.views SET status = 'building' WHERE view_id = :v"), {"v": view_id})
    enqueue(conn, "view.requested", {"view_id": str(view_id), "version": version, "user_id": str(user_id)}, key=f"build:{view_id}:{version}")


def get_definition(conn: Connection, view_id: UUID, version: int) -> ViewDefinition:
    d = conn.execute(text("SELECT definition FROM workspace.view_versions WHERE view_id = :v AND version = :ver"), {"v": view_id, "ver": version}).scalar()
    if d is None:
        raise SluiceError("not_found", "view version not found")
    return ViewDefinition.model_validate(d)


def mark_built(conn: Connection, view_id: UUID, version: int, ok: bool, est_rows: int | None = None, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    if conn.execute(text("SELECT current_version FROM workspace.views WHERE view_id = :v"), {"v": view_id}).scalar() != version:
        return   # a newer version was saved while this one was building
    conn.execute(text("UPDATE workspace.views SET status = :s, confirmed_at = CASE WHEN :ok THEN :now ELSE confirmed_at END WHERE view_id = :v"),
                 {"s": "ready" if ok else "failed", "ok": ok, "now": now, "v": view_id})
    conn.execute(text("UPDATE workspace.view_versions SET est_rows = :e WHERE view_id = :v AND version = :ver"), {"e": est_rows, "v": view_id, "ver": version})


def view_info(conn: Connection, view_id: UUID) -> dict | None:
    r = conn.execute(text("SELECT view_id, user_id, name, status, current_version FROM workspace.views WHERE view_id = :v"), {"v": view_id}).first()
    return dict(r._mapping) if r else None


def scope(conn: Connection, user_id: UUID, view_id: UUID) -> tuple[dict[str, set[str]], int]:
    """What the data assistant may read when the researcher has this view selected: only the tables and columns the view holds, and no more
    rows than its row limit. The view must be the caller's own and ready."""
    info = view_info(conn, view_id)
    if info is None or info["user_id"] != user_id:
        raise SluiceError("not_found", "view not found")
    if info["status"] != "ready":
        raise SluiceError("bad_request", "this view is not ready yet")
    d = get_definition(conn, view_id, info["current_version"])
    out: dict[str, set[str]] = {}
    for tname, cname in conn.execute(text(
            "SELECT t.name, col.name FROM catalog.catalog_columns col JOIN catalog.catalog_tables t ON t.table_id = col.table_id WHERE col.column_id = ANY(:c)"),
            {"c": [c.column_id for c in d.columns]}):
        out.setdefault(tname, set()).add(cname)
    return out, d.row_limit


def list_views(conn: Connection, user_id: UUID) -> list[dict]:
    return [dict(r._mapping) for r in conn.execute(text("SELECT view_id, name, status, current_version FROM workspace.views WHERE user_id = :u ORDER BY name"), {"u": user_id})]


def sync_view_grants(conn: Connection, now: datetime | None = None) -> dict[str, int]:
    """Scheduler job (grant sync): a ready view whose table lost its grant is suspended; a suspended one comes back when grants return."""
    now = now or datetime.now(UTC)
    suspended = conn.execute(text(
        "UPDATE workspace.views v SET status = 'suspended' WHERE v.status = 'ready' AND EXISTS ("
        " SELECT 1 FROM workspace.view_versions vv, jsonb_array_elements_text(vv.definition->'tables') t "
        " WHERE vv.view_id = v.view_id AND vv.version = v.current_version AND NOT EXISTS ("
        "  SELECT 1 FROM access.access_grants g WHERE g.user_id = v.user_id AND g.table_id = t::uuid AND g.revoked_at IS NULL "
        "  AND g.starts_at <= :n AND g.expires_at > :n))"), {"n": now}).rowcount
    restored = conn.execute(text(
        "UPDATE workspace.views v SET status = 'ready' WHERE v.status = 'suspended' AND NOT EXISTS ("
        " SELECT 1 FROM workspace.view_versions vv, jsonb_array_elements_text(vv.definition->'tables') t "
        " WHERE vv.view_id = v.view_id AND vv.version = v.current_version AND NOT EXISTS ("
        "  SELECT 1 FROM access.access_grants g WHERE g.user_id = v.user_id AND g.table_id = t::uuid AND g.revoked_at IS NULL "
        "  AND g.starts_at <= :n AND g.expires_at > :n))"), {"n": now}).rowcount
    return {"suspended": suspended, "restored": restored}
