from alembic import op

from anvil.config import ROOT

revision = "085"
down_revision = "084"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/085_rlgym_e021_template_v2.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 E-021 template v2 activation")
