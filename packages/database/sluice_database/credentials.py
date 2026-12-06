"""Passwords and sign-in attempts. Bad credentials always give the same answer, whatever the reason."""
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sluice_core import auth
from sluice_core.errors import SluiceError, rate_limited
from sluice_core.logs import get_logger
from sqlalchemy import Connection, text

log = get_logger("auth")

MAX_FAILURES = 5
LOCK_MINUTES = 15       # ASSUMPTION: 5 failures lock the account for 15 minutes


def display_name(conn: Connection, user_id: UUID | str) -> str | None:
    """The person's full name for the header, or None when the profile has none yet (a new account before the form is filled in)."""
    return conn.execute(text("SELECT full_name FROM identity.users WHERE user_id = :u"), {"u": str(user_id)}).scalar() or None


def set_password(conn: Connection, user_id: UUID, password: str) -> None:
    h = auth.hash_password(password)
    conn.execute(text(
        "INSERT INTO identity.user_credentials (user_id, password_hash) VALUES (:u, :h) "
        "ON CONFLICT (user_id) DO UPDATE SET password_hash = :h, failed_attempts = 0, locked_until = NULL, updated_at = now()"),
        {"u": user_id, "h": h})


def authenticate(conn: Connection, email: str, password: str, now: datetime | None = None) -> tuple[UUID, str]:
    """Returns (user_id, platform_role) or raises `unauthenticated` (401) or `rate_limited` (429)."""
    now = now or datetime.now(UTC)
    row = conn.execute(text(
        "SELECT u.user_id, u.platform_role, u.account_status, c.password_hash, c.failed_attempts, c.locked_until "
        "FROM identity.users u LEFT JOIN identity.user_credentials c USING (user_id) WHERE u.email = :e"), {"e": email}).first()
    if row is None or row[3] is None:
        auth.check_password(password, auth._DUMMY)
        log.decision("sign-in refused: unknown account or no password set (the caller sees the same message as a wrong password)")
        raise SluiceError("unauthenticated", "wrong email or password")
    uid, role, status, stored, failed, locked = row
    if locked and locked > now:
        log.decision("sign-in refused: the account is locked after repeated failures", user=str(uid), seconds_left=int((locked - now).total_seconds()))
        raise rate_limited(int((locked - now).total_seconds()) + 1)
    if not auth.check_password(password, stored):
        failed += 1
        lock = now + timedelta(minutes=LOCK_MINUTES) if failed >= MAX_FAILURES else None
        conn.execute(text("UPDATE identity.user_credentials SET failed_attempts = :f, locked_until = :l WHERE user_id = :u"),
                     {"f": 0 if lock else failed, "l": lock, "u": uid})
        log.decision("sign-in refused: wrong password" + (" (account now locked)" if lock else ""), user=str(uid), failures=failed, max=MAX_FAILURES)
        raise SluiceError("unauthenticated", "wrong email or password")
    if status != "active":
        log.decision("sign-in refused: the account is not active", user=str(uid), status=status)
        raise SluiceError("unauthenticated", "wrong email or password")
    conn.execute(text("UPDATE identity.user_credentials SET failed_attempts = 0, locked_until = NULL WHERE user_id = :u"), {"u": uid})
    return uid, role


def register(conn: Connection, email: str, password: str, now: datetime | None = None) -> tuple[UUID, str]:
    """Self-service sign-up: a researcher account with no access yet. Access comes only from an approved request.
    The name is filled in on the first step of the access form. Contact details are collected, never verified."""
    import re  # noqa: PLC0415
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
        raise SluiceError("bad_request", "enter a valid email address")
    h = auth.hash_password(password)          # raises bad_request when the password is too short
    if conn.execute(text("SELECT 1 FROM identity.users WHERE email = :e"), {"e": email}).first():
        raise SluiceError("email_taken", "an account with this email already exists; sign in instead")
    uid = conn.execute(text("INSERT INTO identity.users (platform_role, email, full_name, account_status) VALUES ('researcher', :e, '', 'active') RETURNING user_id"),
                       {"e": email}).scalar()
    conn.execute(text("INSERT INTO identity.user_credentials (user_id, password_hash) VALUES (:u, :h)"), {"u": uid, "h": h})
    conn.execute(text("INSERT INTO platform.audit_log (actor_id, actor_type, action, target_type, target_id) VALUES (:u, 'user', 'user.registered', 'user', :u)"), {"u": uid})
    log.decision("new researcher account created; no access until a request is approved", user=str(uid))
    return uid, "researcher"
