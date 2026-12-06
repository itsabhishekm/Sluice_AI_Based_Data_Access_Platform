"""catalog"""
from ddl_loader import run_down, run_up

revision = "0003"
down_revision = '0002'


def upgrade() -> None:
    run_up("0003_catalog")


def downgrade() -> None:
    run_down("0003_catalog")
