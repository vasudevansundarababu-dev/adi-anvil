from alembic import op

from anvil.config import ROOT

revision = "087"
down_revision = "086"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/087_rlgym_d206_gate_rule.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 D-206 gate rule")
