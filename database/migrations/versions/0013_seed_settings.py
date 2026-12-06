"""seed settings"""
from ddl_loader import run_down, run_up

revision = "0013"
down_revision = '0012'


def upgrade() -> None:
    run_up("0013_seed_settings")


def downgrade() -> None:
    run_down("0013_seed_settings")
