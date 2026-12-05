from alembic import op

from anvil.config import ROOT

revision = "093"
down_revision = "092"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/093_rlgym_enterprise_metrics.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym enterprise metric protocols")
