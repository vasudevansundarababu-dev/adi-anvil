from alembic import op

from anvil.config import ROOT

revision = "088"
down_revision = "087"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/088_rlgym_e022_content_identities.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 E-022 content identities")
