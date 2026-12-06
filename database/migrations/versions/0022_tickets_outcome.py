"""tickets outcome"""
from ddl_loader import run_down, run_up

revision = "0022"
down_revision = "0021"


def upgrade() -> None:
    run_up("0022_tickets_outcome")


def downgrade() -> None:
    run_down("0022_tickets_outcome")
