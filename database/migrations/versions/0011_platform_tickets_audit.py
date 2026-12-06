"""platform tickets audit"""
from ddl_loader import run_down, run_up

revision = "0011"
down_revision = '0010'


def upgrade() -> None:
    run_up("0011_platform_tickets_audit")


def downgrade() -> None:
    run_down("0011_platform_tickets_audit")
