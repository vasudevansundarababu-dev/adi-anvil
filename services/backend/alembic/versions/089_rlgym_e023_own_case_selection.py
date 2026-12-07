from alembic import op

from anvil.config import ROOT

revision = "089"
down_revision = "088"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/089_rlgym_e023_own_case_selection.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 own-case selection (E-023)")
