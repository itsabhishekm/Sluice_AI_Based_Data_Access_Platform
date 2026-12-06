"""vectors to qdrant"""
from ddl_loader import run_down, run_up

revision = "0020"
down_revision = "0019"


def upgrade() -> None:
    run_up("0020_vectors_to_qdrant")


def downgrade() -> None:
    run_down("0020_vectors_to_qdrant")
