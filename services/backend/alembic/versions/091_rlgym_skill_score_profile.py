from alembic import op

from anvil.config import ROOT

revision = "091"
down_revision = "090"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/091_rlgym_skill_score_profile.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym skill scoring")
