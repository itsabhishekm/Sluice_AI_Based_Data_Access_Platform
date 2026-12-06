"""drop visitor question limit"""
from ddl_loader import run_down, run_up

revision = "0023"
down_revision = "0022"


def upgrade() -> None:
    run_up("0023_drop_visitor_question_limit")


def downgrade() -> None:
    run_down("0023_drop_visitor_question_limit")
