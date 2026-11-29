from alembic import op

from anvil.config import ROOT

revision = "081"
down_revision = "080"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/081_rlgym_d189_template_moves.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 D-189 project template moves")
