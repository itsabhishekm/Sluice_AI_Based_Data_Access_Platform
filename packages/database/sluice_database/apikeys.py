"""API keys for a ready view. The plaintext is shown once; only its SHA-256 is stored (the key is high-entropy random, so a plain hash is enough)."""
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core.errors import SluiceError
from sqlalchemy import Connection, text

from .access import _audit


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(conn: Connection, user_id: UUID, view_id: UUID, ttl_days: int | None = 90, now: datetime | None = None) -> tuple[UUID, str]:
    now = now or datetime.now(UTC)
    row = conn.execute(text("SELECT status FROM workspace.views WHERE view_id = :v AND user_id = :u"), {"v": view_id, "u": user_id}).first()
    if row is None:
        raise SluiceError("not_found", "view not found")
    if row[0] != "ready":
        raise SluiceError("step_incomplete", f"the view is {row[0]}; keys can only be made for a ready view")
    plain = "sluice_" + secrets.token_urlsafe(32)
    kid = conn.execute(text("INSERT INTO workspace.api_keys (view_id, user_id, key_prefix, key_hash, status, created_at, expires_at) "
                            "VALUES (:v, :u, :p, :h, 'active', :now, :exp) RETURNING key_id"),
                       {"v": view_id, "u": user_id, "p": plain[:8], "h": _hash(plain), "now": now,
                        "exp": now + timedelta(days=ttl_days) if ttl_days else None}).scalar()
    _audit(conn, user_id, "user", "apikey.created", "api_key", kid, {"view_id": str(view_id)})
    return kid, plain


def verify_key(conn: Connection, plain: str | None, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    if not plain:
        raise SluiceError("unauthenticated", "missing API key")
    row = conn.execute(text("SELECT k.key_id, k.user_id, k.view_id, k.status, k.expires_at, v.status FROM workspace.api_keys k "
                            "JOIN workspace.views v USING (view_id) WHERE k.key_hash = :h"), {"h": _hash(plain)}).first()
    if row is None or row[3] != "active" or (row[4] and row[4] < now):
        raise SluiceError("unauthenticated", "invalid or expired API key")
    if row[5] != "ready":
        raise SluiceError("forbidden", f"the view behind this key is {row[5]}")
    conn.execute(text("UPDATE workspace.api_keys SET last_used_at = :n WHERE key_id = :k"), {"n": now, "k": row[0]})
    return {"key_id": row[0], "user_id": row[1], "view_id": row[2]}


def revoke_key(conn: Connection, key_id: UUID, user_id: UUID, now: datetime | None = None) -> None:
    r = conn.execute(text("UPDATE workspace.api_keys SET status = 'revoked', revoked_at = :n, revoked_by = :u "
                          "WHERE key_id = :k AND user_id = :u AND status = 'active'"), {"n": now or datetime.now(UTC), "k": key_id, "u": user_id})
    if not r.rowcount:
        raise SluiceError("not_found", "no active key to revoke")
    _audit(conn, user_id, "user", "apikey.revoked", "api_key", key_id)


def list_keys(conn: Connection, user_id: UUID) -> list[dict]:
    """A researcher's keys. Never the key itself: only the prefix, so a key can be recognised but not recovered."""
    rows = conn.execute(text(
        "SELECT k.key_id, k.view_id, v.name, k.key_prefix, k.status, k.created_at, k.expires_at, k.last_used_at "
        "FROM workspace.api_keys k JOIN workspace.views v USING (view_id) WHERE k.user_id = :u ORDER BY k.created_at DESC"), {"u": user_id}).all()
    iso = lambda t: t.isoformat() if t else None  # noqa: E731
    return [dict(key_id=str(a), view_id=str(b), view_name=c, prefix=d, status=e, created_at=iso(f), expires_at=iso(g), last_used_at=iso(h))
            for a, b, c, d, e, f, g, h in rows]
