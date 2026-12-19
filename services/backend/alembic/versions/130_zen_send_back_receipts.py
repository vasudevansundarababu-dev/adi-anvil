from alembic import op

from anvil.config import ROOT

revision = "130"
down_revision = "129"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/130_zen_send_back_receipts.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
