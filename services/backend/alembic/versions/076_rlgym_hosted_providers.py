from alembic import op

from anvil.config import ROOT

revision = "076"
down_revision = "075"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/076_rlgym_hosted_providers.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 hosted providers")
