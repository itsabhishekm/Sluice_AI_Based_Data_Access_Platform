"""access"""
from ddl_loader import run_down, run_up

revision = "0004"
down_revision = '0003'


def upgrade() -> None:
    run_up("0004_access")


def downgrade() -> None:
    run_down("0004_access")
