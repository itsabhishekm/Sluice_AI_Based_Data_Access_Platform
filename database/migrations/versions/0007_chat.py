"""chat"""
from ddl_loader import run_down, run_up

revision = "0007"
down_revision = '0006'


def upgrade() -> None:
    run_up("0007_chat")


def downgrade() -> None:
    run_down("0007_chat")
