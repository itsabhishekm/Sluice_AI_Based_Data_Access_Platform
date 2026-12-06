"""intent_embedding"""
from ddl_loader import run_down, run_up

revision = "0015"
down_revision = '0014'


def upgrade() -> None:
    run_up("0015_intent_embedding")


def downgrade() -> None:
    run_down("0015_intent_embedding")
