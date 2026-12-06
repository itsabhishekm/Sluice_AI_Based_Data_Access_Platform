"""tickets access reason"""
from ddl_loader import run_down, run_up

revision = "0024"
down_revision = "0023"


def upgrade() -> None:
    run_up("0024_tickets_access_reason")


def downgrade() -> None:
    run_down("0024_tickets_access_reason")
