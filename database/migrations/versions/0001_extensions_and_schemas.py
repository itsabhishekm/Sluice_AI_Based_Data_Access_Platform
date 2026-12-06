"""extensions and schemas"""
from ddl_loader import run_down, run_up

revision = "0001"
down_revision = None


def upgrade() -> None:
    run_up("0001_extensions_and_schemas")


def downgrade() -> None:
    run_down("0001_extensions_and_schemas")
