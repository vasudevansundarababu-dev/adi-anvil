from alembic import op

from anvil.config import ROOT

revision = "078"
down_revision = "077"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/078_rlgym_uptime_lines.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 uptime lines")
