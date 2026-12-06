"""drift engine"""
from ddl_loader import run_down, run_up

revision = "0017"
down_revision = '0016'


def upgrade() -> None:
    run_up("0017_drift_engine")


def downgrade() -> None:
    run_down("0017_drift_engine")
