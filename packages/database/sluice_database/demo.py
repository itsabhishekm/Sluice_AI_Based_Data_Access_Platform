"""Demo reset: put the control plane and the demo data back to a known state.

DESTRUCTIVE. It empties every control-plane table except the platform settings and the guardrail codes (those are kept, because
they are configuration, not activity), then seeds a small catalog, two admins and three researchers. `scripts/demo-reset` is the only
caller and refuses to run unless the environment says it is a demo, dev or test system.
"""
import json
from datetime import UTC, datetime

from sluice_core import auth
from sqlalchemy import Connection, text

from .demo_data import CATALOG, DATABASES, TOPICS, build_tables

SCHEMAS = ("identity", "catalog", "access", "workspace", "chat", "monitor", "platform")
# Open design values (Part 2 and Part 6). Only filled in when still null, and only because a demo cannot build a view without them.
DEMO_SETTINGS = {"view_max_rows": 1000, "throttle_factor": 0.5}
USERS = [  # (email, name, role, organisation, orcid, verified)
    ("priya.raman@sluice.example", "Priya Raman", "admin", None, None, True),
    ("marcus.hale@sluice.example", "Marcus Hale", "admin", None, None, True),
    ("elena.marquez@lakeshore-university.example", "Dr. Elena Marquez", "researcher", "Lakeshore University", "0000-0001-0000-0001", True),
    ("daniel.okafor@mailbox.example", "Daniel Okafor", "researcher", None, None, False),
    ("mei.tanaka@harborview-institute.example", "Mei Tanaka", "researcher", "Harborview Institute of Public Health", "0000-0001-0000-0002", True),
]
COLUMNS = CATALOG["isolates"][5]          # the small reset seeds the isolates table only; `demo_mock` seeds all six tables


def wipe(conn: Connection) -> None:
    settings = conn.execute(text("SELECT key, value::text AS value, updated_at FROM platform.platform_settings")).mappings().all()
    codes = conn.execute(text("SELECT code, section, check_kind, description FROM platform.guardrail_codes")).mappings().all()
    names = [f"{s}.{t}" for s, t in conn.execute(text("SELECT schemaname, tablename FROM pg_tables WHERE schemaname = ANY(:s)"), {"s": list(SCHEMAS)})]
    conn.execute(text("TRUNCATE " + ", ".join(names) + " RESTART IDENTITY CASCADE"))
    # settings point at admins, so the TRUNCATE ... CASCADE emptied them too: put them back (without the admin link, which no longer exists)
    for r in settings:
        conn.execute(text("INSERT INTO platform.platform_settings (key, value, updated_at) VALUES (:key, CAST(:value AS jsonb), :updated_at)"), dict(r))
    for r in codes:
        conn.execute(text("INSERT INTO platform.guardrail_codes (code, section, check_kind, description) VALUES (:code, :section, :check_kind, :description)"), dict(r))


def seed(conn: Connection, password: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    pw_hash = auth.hash_password(password)
    ids: dict[str, str] = {}
    for email, name, role, org, orcid, verified in USERS:
        uid = conn.execute(text(
            "INSERT INTO identity.users (platform_role, email, full_name, affiliation_org, orcid, email_verified_at, account_status) "
            "VALUES (:r, :e, :n, :o, :orc, :v, 'active') RETURNING user_id"),
            {"r": role, "e": email, "n": name, "o": org, "orc": orcid, "v": now if verified else None}).scalar()
        conn.execute(text("INSERT INTO identity.user_credentials (user_id, password_hash) VALUES (:u, :h)"), {"u": uid, "h": pw_hash})
        if role == "admin":
            conn.execute(text("INSERT INTO identity.admins (admin_id, admin_role) VALUES (:a, :r)"), {"a": uid, "r": "owner" if email.startswith("admin1") else "reviewer"})
        ids[email] = str(uid)
    db = conn.execute(text("INSERT INTO catalog.catalog_databases (name, description) VALUES ('pathogen_surveillance', :d) RETURNING database_id"), {"d": DATABASES["pathogen_surveillance"]}).scalar()
    tb = conn.execute(text(
        "INSERT INTO catalog.catalog_tables (database_id, name, description, record_grain, example_questions, row_estimate) VALUES "
        "(:d, 'isolates', :desc, 'one row per isolate', :ex, 500) RETURNING table_id"),
        {"d": db, "desc": CATALOG["isolates"][1], "ex": CATALOG["isolates"][3]}).scalar()
    for name, typ, desc, tier in COLUMNS:
        conn.execute(text("INSERT INTO catalog.catalog_columns (table_id, name, data_type, description, tier, tier_source) VALUES (:t, :n, :d, :x, :tier, 'steward')"),
                     {"t": tb, "n": name, "d": typ, "x": desc, "tier": tier})
    for t in TOPICS:
        conn.execute(text("INSERT INTO catalog.topics (name) VALUES (:n)"), {"n": t})
    for tbl in ("drift_config", "collusion_config"):
        conn.execute(text(f"INSERT INTO monitor.{tbl} (version, status, config) VALUES (1, 'live', '{{}}')"))
    for k, v in DEMO_SETTINGS.items():
        conn.execute(text("UPDATE platform.platform_settings SET value = CAST(:v AS jsonb) WHERE key = :k AND value = 'null'::jsonb"), {"k": k, "v": json.dumps(v)})
    return {"users": ids, "table_id": str(tb)}


def reset_control(conn: Connection, password: str, now: datetime | None = None) -> dict:
    wipe(conn)
    return seed(conn, password, now)


def reset_data(conn: Connection) -> None:
    """Drop every researcher view schema (u_*) and recreate the synthetic demo table. All values are generated, none are real."""
    build_tables(conn, only=("isolates",), sizes={"isolates": 500})
