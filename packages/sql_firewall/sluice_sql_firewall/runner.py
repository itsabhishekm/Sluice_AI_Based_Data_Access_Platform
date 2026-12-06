"""Run a filtered SELECT in a read-only transaction with a statement timeout, optionally as a restricted database role."""
import re

from sqlalchemy import Engine, text

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def run_select(engine: Engine, filtered_sql: str, timeout_seconds: int, search_path: str | None = None,
               role: str | None = None) -> list[dict]:
    for name in (search_path, role):
        if name is not None and not _IDENT.match(name):
            raise ValueError(f"invalid identifier {name!r}")
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_seconds) * 1000}"))
        if role:
            conn.execute(text(f"SET LOCAL ROLE {role}"))      # the database enforces what the filter already checked
        if search_path:
            conn.execute(text(f"SET LOCAL search_path TO {search_path}"))
        rows = conn.execute(text(filtered_sql)).mappings().all()
        conn.rollback()
        return [dict(r) for r in rows]


def create_view(engine: Engine, schema: str, view_name: str, filtered_sql: str) -> int:
    """Create (or replace) a view in a per-researcher schema on the data plane and return its row count.
    `filtered_sql` must already have passed check_sql. The researcher's data role gets SELECT on this view only."""
    for name in (schema, view_name):
        if not _IDENT.match(name):
            raise ValueError(f"invalid identifier {name!r}")
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        # CREATE OR REPLACE VIEW cannot rename or reorder columns, which is exactly what a new version of a view does,
        # so the old one is dropped first. Both statements run in one transaction: readers never see a missing view.
        conn.execute(text(f"DROP VIEW IF EXISTS {schema}.{view_name}"))
        conn.execute(text(f"CREATE VIEW {schema}.{view_name} AS {filtered_sql}"))
        return conn.execute(text(f"SELECT count(*) FROM {schema}.{view_name}")).scalar()


def read_view(engine: Engine, schema: str, view_name: str, limit: int, timeout_seconds: int) -> list[dict]:
    for name in (schema, view_name):
        if not _IDENT.match(name):
            raise ValueError(f"invalid identifier {name!r}")
    return run_select(engine, f"SELECT * FROM {schema}.{view_name} LIMIT {int(limit)}", timeout_seconds)


def view_names(user_id, view_id) -> tuple[str, str]:
    """Deterministic schema and view names from ids, so nothing a user typed becomes an identifier."""
    return f"u_{str(user_id).replace('-', '')[:16]}", f"v_{str(view_id).replace('-', '')[:16]}"
