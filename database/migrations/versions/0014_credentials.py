"""credentials"""
from ddl_loader import run_down, run_up

revision = "0014"
down_revision = '0013'


def upgrade() -> None:
    run_up("0014_credentials")


def downgrade() -> None:
    run_down("0014_credentials")
