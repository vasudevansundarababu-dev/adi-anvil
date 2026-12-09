from alembic import op

from anvil.config import ROOT

revision = "102"
down_revision = "101"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/102_live_approval_operator_mode.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only Live Approval operator provenance")
