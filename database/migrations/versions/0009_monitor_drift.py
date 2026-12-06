"""monitor drift"""
from ddl_loader import run_down, run_up

revision = "0009"
down_revision = '0008'


def upgrade() -> None:
    run_up("0009_monitor_drift")


def downgrade() -> None:
    run_down("0009_monitor_drift")
