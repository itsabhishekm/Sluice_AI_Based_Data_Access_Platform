"""tickets name and reason"""
from ddl_loader import run_down, run_up

revision = "0021"
down_revision = "0020"


def upgrade() -> None:
    run_up("0021_tickets_name_reason")


def downgrade() -> None:
    run_down("0021_tickets_name_reason")
