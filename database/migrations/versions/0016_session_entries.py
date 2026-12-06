"""session entries"""
from ddl_loader import run_down, run_up

revision = "0016"
down_revision = '0015'


def upgrade() -> None:
    run_up("0016_session_entries")


def downgrade() -> None:
    run_down("0016_session_entries")
