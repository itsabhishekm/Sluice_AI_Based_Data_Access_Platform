"""workspace"""
from ddl_loader import run_down, run_up

revision = "0006"
down_revision = '0005'


def upgrade() -> None:
    run_up("0006_workspace")


def downgrade() -> None:
    run_down("0006_workspace")
