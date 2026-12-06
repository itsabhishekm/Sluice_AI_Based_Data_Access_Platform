"""shadow mode, volume check"""
from ddl_loader import run_down, run_up

revision = "0019"
down_revision = "0018"


def upgrade() -> None:
    run_up("0019_shadow_volume_copilot")


def downgrade() -> None:
    run_down("0019_shadow_volume_copilot")
