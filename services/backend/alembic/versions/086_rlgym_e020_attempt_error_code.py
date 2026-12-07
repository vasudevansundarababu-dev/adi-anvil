from alembic import op

from anvil.config import ROOT

revision = "086"
down_revision = "085"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/086_rlgym_e020_attempt_error_code.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 E-020 attempt error code")
