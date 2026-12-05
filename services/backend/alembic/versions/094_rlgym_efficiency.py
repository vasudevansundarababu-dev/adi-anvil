from alembic import op

from anvil.config import ROOT

revision = "094"
down_revision = "093"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/094_rlgym_efficiency.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym run efficiency evidence")
