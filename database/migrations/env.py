"""Alembic environment. The URL is read from SLUICE_DATABASE_URL."""
import os
import sys

from alembic import context
from sqlalchemy import create_engine, pool

sys.path.insert(0, os.path.dirname(__file__))

config = context.config


def database_url() -> str:
    url = os.environ.get("SLUICE_DATABASE_URL")
    if not url:
        raise RuntimeError("Set SLUICE_DATABASE_URL, for example postgresql+psycopg://user:pass@localhost:5432/sluice")
    return url


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
