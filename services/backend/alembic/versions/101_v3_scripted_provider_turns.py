from alembic import op

from anvil.config import ROOT

revision = "101"
down_revision = "100"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/101_v3_scripted_provider_turns.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only scripted provider turn evidence")
