"""monitor config"""
from ddl_loader import run_down, run_up

revision = "0008"
down_revision = '0007'


def upgrade() -> None:
    run_up("0008_monitor_config")


def downgrade() -> None:
    run_down("0008_monitor_config")
