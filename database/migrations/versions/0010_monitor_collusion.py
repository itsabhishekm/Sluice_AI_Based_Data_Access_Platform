"""monitor collusion"""
from ddl_loader import run_down, run_up

revision = "0010"
down_revision = '0009'


def upgrade() -> None:
    run_up("0010_monitor_collusion")


def downgrade() -> None:
    run_down("0010_monitor_collusion")
