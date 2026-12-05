from alembic import op

from anvil.config import ROOT

revision = "092"
down_revision = "091"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/092_rlgym_report_jobs.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym report jobs")
