"""platform foundation"""
from ddl_loader import run_down, run_up

revision = "0005"
down_revision = '0004'


def upgrade() -> None:
    run_up("0005_platform_foundation")


def downgrade() -> None:
    run_down("0005_platform_foundation")
