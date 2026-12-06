"""roles"""
from ddl_loader import run_down, run_up

revision = "0012"
down_revision = '0011'


def upgrade() -> None:
    run_up("0012_roles")


def downgrade() -> None:
    run_down("0012_roles")
