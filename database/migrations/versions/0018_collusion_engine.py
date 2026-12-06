"""collusion engine"""
from ddl_loader import run_down, run_up

revision = "0018"
down_revision = '0017'


def upgrade() -> None:
    run_up("0018_collusion_engine")


def downgrade() -> None:
    run_down("0018_collusion_engine")
