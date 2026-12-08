from alembic import op

from anvil.config import ROOT

revision = "099"
down_revision = "098"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/099_governed_run_inputs.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only governed run inputs")
