"""identity"""
from ddl_loader import run_down, run_up

revision = "0002"
down_revision = '0001'


def upgrade() -> None:
    run_up("0002_identity")


def downgrade() -> None:
    run_down("0002_identity")
