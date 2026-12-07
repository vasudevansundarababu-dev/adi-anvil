from alembic import op

from anvil.config import ROOT

revision = "075"
down_revision = "074"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/075_rlgym_hourly_price.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 hourly price")
