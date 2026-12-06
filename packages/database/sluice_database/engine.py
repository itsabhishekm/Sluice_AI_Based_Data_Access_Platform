import os

from sqlalchemy import Engine, create_engine


def make_engine(url: str | None = None, *, guarded: bool = False) -> Engine:
    """`guarded=True` (the worker) makes the database fail fast instead of waiting forever: a statement that waits on a lock longer
    than SLUICE_DB_LOCK_TIMEOUT_MS (default 10 s) or runs longer than SLUICE_DB_STATEMENT_TIMEOUT_MS (default 120 s) raises, so one stuck job
    shows up as a logged error and cannot freeze every request behind it."""
    url = url or os.environ.get("SLUICE_DATABASE_URL")
    if not url:
        raise RuntimeError("SLUICE_DATABASE_URL is not set")
    if not guarded:
        return create_engine(url, pool_pre_ping=True)
    lock_ms = int(os.environ.get("SLUICE_DB_LOCK_TIMEOUT_MS", "10000"))
    stmt_ms = int(os.environ.get("SLUICE_DB_STATEMENT_TIMEOUT_MS", "120000"))
    return create_engine(url, pool_pre_ping=True, connect_args={"options": f"-c lock_timeout={lock_ms} -c statement_timeout={stmt_ms}"})
