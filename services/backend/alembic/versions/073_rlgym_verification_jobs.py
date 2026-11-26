from alembic import op

from anvil.config import ROOT

revision = "073"
down_revision = "072"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/073_rlgym_verification_jobs.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 verification jobs")
