from alembic import op

from anvil.config import ROOT

revision = "090"
down_revision = "089"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/090_rlgym_live_attempt_dispatch.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym live attempt dispatch tracking")
