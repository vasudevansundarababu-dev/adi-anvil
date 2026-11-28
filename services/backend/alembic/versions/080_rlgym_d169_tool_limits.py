from alembic import op

from anvil.config import ROOT

revision = "080"
down_revision = "079"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/080_rlgym_d169_tool_limits.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 D-169 tool limits")
